<h1 align="center">
  <img src="app/resource/images/logo.png" width="36" align="middle" alt=""> Seraphine
</h1>

<p align="center">
  League of Legends companion for Windows and macOS<br>
  <a href="https://github.com/Ezeki3lRchy/Seraphine/releases/latest"><b>Download</b></a> ·
  <a href="#use-a-prebuilt-package">Quick start</a> ·
  <a href="readme.zh-CN.md">简体中文</a>
</p>

<div align="center">

  [![License](https://img.shields.io/github/license/Ezeki3lRchy/Seraphine?style=flat&label=License)](https://github.com/Ezeki3lRchy/Seraphine/blob/main/LICENSE)
  [![Forks](https://img.shields.io/github/forks/Ezeki3lRchy/Seraphine?style=flat&label=Forks)](https://github.com/Ezeki3lRchy/Seraphine/forks)
  [![Stars](https://img.shields.io/github/stars/Ezeki3lRchy/Seraphine?style=flat&label=Stars)](https://github.com/Ezeki3lRchy/Seraphine/stargazers)
  [![Release](https://img.shields.io/github/v/release/Ezeki3lRchy/Seraphine?style=flat&label=Release)](https://github.com/Ezeki3lRchy/Seraphine/releases/latest)

</div>

<p align="center">
  <a href="docs/screenshots/hero.png"><img src="docs/screenshots/hero.png" alt="Team gold difference, all ten champions ranked by item value and five teammates’ recent games"></a><br>
  <b>Game Information</b> · Sample data · Click any image to enlarge
</p>

<table>
  <tr>
    <td width="52%" align="center">
      <a href="docs/screenshots/match-history.png"><img src="docs/screenshots/match-history.png" alt="Career filters and recent matches with KDA, items, scores and both teams"></a><br>
      <b>Match history</b>
    </td>
    <td width="48%" align="center" rowspan="2">
      <a href="docs/screenshots/runes.png"><img src="docs/screenshots/runes.png" alt="Champion matchups, recommended rune pages and the selected rune tree"></a><br>
      <b>OP.GG runes</b>
    </td>
  </tr>
  <tr>
    <td align="center">
      <a href="docs/screenshots/clips.png"><img src="docs/screenshots/clips.png" alt="Media library showing clip tags, time ranges and filters for champion, result and game mode"></a><br>
      <b>Saved clips</b>
    </td>
  </tr>
</table>

This fork of [Zzaphkiel/Seraphine](https://github.com/Zzaphkiel/Seraphine) uses PySide6 and ships native packages for Windows and macOS.
See the [release notes](document/notice.md) for changes by version.

## Highlights ✨
- 🎮 **Champ select on autopilot**: auto-accept matches, auto-pick and auto-ban in champ select, auto-accept champion-swap requests.
- **Solo/Duo scouting** shows allies during champion select when Seraphine can identify them, including in Streamer Mode.
  Opponents appear as the game loads.
- 📊 **Auto-scout every lobby**: the same player cards in normal queues, Flex, ARAM and custom games, plus on-demand lookups for any same-server summoner, and for players of non-Chinese servers while the client is closed.
- 🧠 **One-click OP.GG runes &amp; builds**: auto-show tier lists, builds and skill order, apply runes in one click; ARAM champion buffs when you hover a teammate's portrait in champ select.
- ⏱️ **In-game panels** include a team lead chart with a match-wide item value ranking and a cooldown ledger for enemy abilities, summoner spells (including Hexflash) and items.
  Click an ability, spell or item to start its timer.
  Both overlays are off by default.
- **Career** shows match scores, average ranks where available, play style and champion statistics for the season.
- **Recording and review** lets you [connect OBS](#link-obs-recordings-to-your-matches) or [review an existing video](#review-a-recording) with notes, favorites and clips.
- **Game settings** lets you change League's hotkeys, quick cast, camera, interface, sound and video [before a game starts](#change-leagues-in-game-settings), lock them, and keep several sets to switch between.
- **Account switch** (Windows) signs in to another of your own Riot accounts and opens League [with one click](#switch-between-your-accounts).
- 🍏 **Native macOS / Apple Silicon**: drag the `.dmg` and go, in-app **Update and Restart**, no Windows environment required.

## Getting started 🤗

### Use a prebuilt package
Go to the [**latest release page**](https://github.com/Ezeki3lRchy/Seraphine/releases/latest) and download the package for your platform from Assets:

| Platform | Package | How to use |
|----------|---------|------------|
| **Windows** | `Seraphine.7z` | Extract anywhere, then double-click `Seraphine.exe` |
| **macOS** | `Seraphine.dmg` | Open the `.dmg` and drag `Seraphine.app` into `Applications` |

> **First launch on macOS**: the `.app` is currently an **unsigned** build, so Gatekeeper quarantines it after download. Run this once in Terminal to clear the quarantine:
> ```shell
> xattr -cr /Applications/Seraphine.app
> ```
> After that just double-click to launch; later versions can be installed in-app via **Update and Restart**.

> **Builds are not code-signed.** On Windows, SmartScreen or your antivirus may warn about `Seraphine.exe` (an unrecognised publisher); that is expected for an unsigned build. The in-app updater trusts this repository's GitHub Releases, which it reads over HTTPS, and checks the SHA-256 digest GitHub reports for the file it downloaded. That protects against a corrupted or tampered download; it does not protect against a compromised repository or release.

### Or run from source
Works on Windows, macOS and Linux.
The pinned dependencies require **Python 3.11 or later**.
Release builds use Python 3.12.

```shell
git clone https://github.com/Ezeki3lRchy/Seraphine.git
cd Seraphine
```

Create and activate a virtual environment (either `venv` or `conda`):
```shell
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
```

Install dependencies and run:
```shell
pip install -r requirements.txt
python main.py
```

> `python main.py --version` prints the version without launching the client — handy as a smoke test. Full functionality requires a logged-in League of Legends client (LCU); CN-server match history additionally needs a CN client session (an SGP token).
> With the client closed, the Career page can still show players of non-Chinese servers, with data from OP.GG.

### Connect to League

Open the League client yourself or select an installation on the waiting screen and choose **Start LOL Client**.
On Windows, Seraphine supports Riot and Tencent installations.
If Riot Client opens and asks you to start the game, select **Play** there.
If the launcher is missing or the wrong installation opens, check **Settings → General → Client Path**.
On macOS, select the `League of Legends.app` bundle.

### Switch between your accounts

On Windows, **Start → My accounts** keeps your own Riot accounts and switches between them with one click.
It works with the Riot Client, so not with the servers run by Tencent.

1. Click **Add account → Enter user name and password**, or sign in in the Riot Client yourself with **Stay signed in** ticked and choose **Take the account that is signed in now**.
2. Click **Log in** next to an account.
   Seraphine checks the client first. If the selected account is already signed in, it opens League without restarting Riot Client.
   To switch accounts, it closes the previous client and starts Riot Client with the selected account.
   The row shows the current step. While Seraphine confirms the account, it gives Riot Client time to open League automatically.

The first time, Seraphine puts the user name and password into the Riot Client's login page and ticks **Stay signed in**.
After that it brings back the saved sign-in, and needs the password only when Riot has ended that sign-in.
If the Riot Client shows a picture puzzle or asks for a code, answer it there; Seraphine waits for you.
If Riot Client cannot confirm a previously used account, Seraphine warns you and sends no further launch request. Riot Client may already have opened League, so check the account before playing.
An account that you took while it was signed in has no password in Seraphine: sign in yourself when the Riot Client asks, or add its login with **Change user name or password** in the menu of its row.
A switch signs out the account that is signed in, and Seraphine keeps its sign-in only when it is in the list.
Seraphine does not switch during champion select or a game.

User names, passwords and sign-ins are encrypted by Windows for your Windows user on this PC, so a copy of the configuration directory cannot be used on another PC.
Any program that runs under your Windows user could still decrypt them, as with passwords saved in a browser.
**Remove from the list** deletes all of them for that account.

The Riot Client gives every account its own in-game settings; [lock the settings](#change-leagues-in-game-settings) to play with the same ones everywhere.

### Choose the interface language

Seraphine starts in English on a fresh install and keeps your saved language when you update.
Open **Settings → Personalization → Language**, choose **English**, **简体中文**, **日本語**, **한국어** or **Français**, then quit Seraphine and start it again.
If the close button only hides the window, choose **Quit** in the menu of the tray icon.
**Use system setting** follows your system language and falls back to English if it is unsupported.

Champion names and other text supplied by the League client may stay in the client’s language.

### Choose the window size

Open **Settings → Personalization → Window size** and choose **1280 × 720**, **1440 × 810** (the default), **1600 × 900** or **1920 × 1080**.
The window changes at once, and Seraphine opens with that size next time.
Larger sizes that do not fit your screen are greyed out; on a screen too small for **1280 × 720**, that size is cut to fit.
When you move the window to a smaller screen, it takes the largest size that fits there, and returns to your size on a larger screen.
The window cannot be dragged to another size or maximized: these four keep the 16:9 shape, so a 16:9 recording fills the player without black bars while the navigation is expanded.
At **1280 × 720**, collapse the navigation to see all five players of a team side by side on **Game Information**; the larger sizes show them with the navigation expanded.
At 100% zoom, player names in match rows, saved dates and settings descriptions use 14 px text.
To make text and buttons larger together, change **Interface zoom** and restart Seraphine.

### Uninstalling Seraphine 😑
Close Seraphine and remove the program folder or app.
The configuration directory also holds your local recording index, notes, clip ranges and saved accounts.
[Back up your library](#moving-a-library) before deleting that directory if you want to keep your review work.

| Platform | Config directory |
|----------|------------------|
| Windows | `%AppData%\Seraphine` |
| macOS | `~/Library/Application Support/Seraphine` |
| Linux | `~/.config/Seraphine` |

## Feature overview (work in progress) 🥰
- Match-history lookup (Teamfight Tactics not supported)
  - Look up summoners on the same server ✅
  - Look up players of non-Chinese servers with the client closed, from OP.GG ✅
  - Auto-look-up teammates after entering champ select ✅
  - Auto-look-up opponents after the game starts ✅

- Other assistance
  - Auto B/P
    - Auto-accept a match once found ✅
    - Minimize the client again when a found match brings it to the front ✅ (Windows)
    - Auto-pick your champion in champ select ✅
    - Auto-ban in the ban phase (including auto empty-ban) ✅
    - Auto-accept champion-swap / position-swap requests from teammates ✅

  - External data display
    - Show ARAM champion buffs when you hover a teammate's portrait in champ select ✅
    - Show OPGG champion tier list automatically ✅
    - Show OPGG builds & skill order, set runes in one click ✅

  - Game features
    - Create a 5v5 custom practice lobby ✅
    - Spectate a same-server player under **Client tools → Lobby and spectating → Spectate**.
      Use **LCU API** unless the connected Tencent server supplies the spectator credentials required by **CMD**.
    - [Change League's in-game settings](#change-leagues-in-game-settings) before a game starts ✅
    - Lock them, so that the client and the game cannot change them ✅
    - Keep several copies, export them to a file and import them again ✅

  - Client features
    - Auto-reconnect after a disconnect ✅
    - Fix the end-of-game infinite-loading / shrunken client ✅ (Windows)
    - Hot-restart the client ✅

  - Personalization
    - Change your profile background ✅
    - Change your online status ✅
    - Change your status message ✅
    - Change the rank shown on your status card ✅
    - Remove all challenge medals in one click ✅
    - Remove your avatar frame in one click ✅

> A few capabilities that depend on native Windows window handles (fixing the shrunken end-screen, docking the OPGG overlay to the client window) gracefully degrade on macOS — these will be filled in over later polishing stages.

### Find and review a match

In **Career → Advanced filters**, add up to eight groups for result, position, champions played, opposing champions and clean samples.
Conditions in a group all have to match.
Choose whether any or all inclusion groups must match, then use exclusion groups to remove unwanted matches.
**Find matches** targets 1–100 games and can fetch up to 12 more pages over 90 seconds from the League client.
OP.GG searches only the games already loaded.
A missing lineup or position can leave a match unclassified.

In a match timeline, select a kill marker or **Review kills** to see the time, participants, position and damage taken and dealt by the victim.
If multiple kills overlap, choose an event at the top.
The detail depends on the recorded timeline and distinguishes missing damage from zero.

### Choose how to use the client tools

- Under **Automation → Auto swap from the ARAM bench**, choose up to six champions in order, then enable the switch.
  After the first pick the tool waits 1–10 seconds (3 by default) and checks for a higher-ranked eligible champion before acting.
  A manual change cancels further automatic swaps for that lobby.
- Select **Quick messages** below **Game Information** in the sidebar, or click the two chat bubbles when the sidebar is collapsed.
  **Overlays → Game chat → Quick messages → Configure** opens the same editor.
  Choose a **Shortcut action**, check **Enable the in-game shortcut** and click **Save**. The shortcut is off by default. The default key combination is **Ctrl+Shift+F8**.
  - **Copy next** (default) copies one line while League is in front. Pick a preset or **Custom lines**, then paste the copied line in the desired channel and press Enter.
  - **One-click chat (experimental)** opens or closes a panel during play. Edit up to 12 lines of 240 UTF-8 bytes each. Slash commands are excluded. **Preview panel** lets you try your lines without sending anything.
    In borderless or windowed mode, bring League to the front and press the shortcut.
    The panel can open while the game loads, even without complete rosters in custom or bot games.
    If it shows **Waiting for live player data**, you can select a line once play starts and the game identifies you as a player.
    If the editor contains unsaved changes or a visible preview, choose **Save** or **Cancel** first.
    During a match, you can also click **Save and open in game** and switch back to League within 30 seconds to open the panel once, even if the shortcut is unavailable.
    Seraphine retries shortcut registration while League stays in front.
    On Windows, the panel also checks whether the registered combination is held while League is in front.
    Holding the keys toggles the panel only once.
    Choose the chat channel in League and **close the chat box** before clicking a line. The panel stays open. Each click requests one message with no fixed delay in Seraphine. Nothing repeats automatically. Switching away from League or enabling **Streamer privacy** closes the panel.

    This action simulates keyboard input. An open chat box could submit an existing draft. Keep the game in front and avoid switching windows while sending. The app cannot see the channel, check for a draft or confirm delivery. macOS requires Accessibility permission. The game may ignore simulated keys, and [Riot's rules](https://www.riotgames.com/en/terms-of-service) restrict unauthorized automation and chat spam. Use **Copy next** if unsure.
- In **Client tools**, review available event and mission rewards and confirm the selected reward before claiming it.
  Search friends by Riot ID or group and review the exact names before removing anyone.
  The recent filter uses available lineups from up to 20 matches.
- **Streamer privacy** hides names and notes in Game Information, masks the sidebar, Home account list and live item values panel, and disables friend management.
  Career, Saved Players, Media and the game can still show identities.
  The setting does not prevent screen capture.

## Change League's in-game settings
**Game settings** in the navigation shows the settings you otherwise change inside a game or in Practice Tool.
The names of the settings are League's own, in the language of the interface.

1. Open a tab: **Hotkeys**, **Game**, **Camera**, **Interface**, **Sound** or **Video**.
2. Change what you want.
   Changed rows get a colored mark.
   For a key, click its button and press the new key, or click in the box with a mouse button.
   Seraphine tells you which other settings use that key.
3. Press **Save**, or **Discard** to go back.

Settings can be changed with the League client open or closed, but not while a game is running, because the game writes its own settings when it ends.
With the client open, a save also goes to your account.
With the client closed, only the files on this computer change, and the client puts your account's settings back at the next login unless you lock them.

**Lock settings** makes the game's settings files read-only, so that the client and the game cannot change them.
You can still change the settings in Seraphine while they are locked.
Turn the switch off to unlock them.

**Copies and files** keeps several sets of settings:
- **Save a copy** stores the current settings under a name, and **Use** switches to them.
- **Export to a file** writes the settings to a file for another computer or a friend.
  The name of your microphone is left out.
- **Import a file** reads such a file, or one of the game's own files: `PersistedSettings.json`, `game.cfg` or `input.ini`.
  Seraphine checks the file first and lists what will change, and you choose which parts to take.
- **Automatic copies** are made before Seraphine changes the game's files.
  **Restore** puts those exact files back.

If the game's files are damaged, the page shows only your copies, and you can restore one to repair them.

Copies are stored in `game_settings/` next to Seraphine's `config.json`.
If the page says that the files were not found, choose the client's folder in **Settings**, or play one game so that the game makes them.

## Link OBS recordings to your matches

The sidebar, tray menu and **Media library → OBS settings** each offer two ways to open OBS.

- **Start OBS** opens OBS directly.
  On Windows, Seraphine looks for OBS Studio in your Steam libraries and in standalone installations without starting Steam.
- **Start OBS via Steam** asks Steam to open [OBS Studio](https://store.steampowered.com/app/1905180/OBS_Studio/) from your library so Steam can track your hours.
  If you started OBS directly, finish recording and exit OBS before choosing this button.

The Windows program selection applies only to **Start OBS**.
If prompted, select `obs64.exe` in the OBS installation’s `bin/64bit` folder.
Seraphine remembers your choice on this computer.
To switch installations, use **Choose OBS program** in **OBS settings**.
You can open OBS without linking recordings or enabling automatic recording.

1. If OBS has never run, open it once and exit completely.
2. In Seraphine, open **Media library** and choose **OBS settings**.
   Select **Auto-record matches** for automatic start and stop, or leave it off to use your usual hotkeys.
   If the WebSocket server is off, close OBS before setup.
   Choose **Set up OBS** and confirm.
   If you already set up OBS, choose **Save and connect** after changing the automatic recording or renaming options.
3. Open OBS with either button and check the status in Seraphine before starting a game.
   When OBS is ready, the card reads **Connected. Waiting for a recording.**
   Keep both apps running until the match result is available.
4. In OBS, open **Settings → Output** and check **Video Encoder** for recording.
   Choose the encoder for your graphics card, such as NVENC for NVIDIA, so recording has less effect on your game.
   The first time OBS connects, Seraphine reminds you to check this.
   Choose **Recording tips** in the reminder or the OBS card for the steps.
5. In your own match details, choose **Review in Seraphine** beside **Copy game ID**.
   The movie icon still opens the system player and lets you choose between recordings.

On each connection Seraphine reads the local WebSocket port and password from OBS and asks OBS for the recording folder.
It never stores the password in Seraphine settings.
After changing the folder in OBS, reconnect with **Save and connect**.

Setup supports the standard OBS WebSocket v5 JSON configuration on Windows and macOS.
To enable a disabled server, setup requires password authentication and backs up the original `config.json` as `config.seraphine-*.bak` in the same folder before changing only `server_enabled`.
Keep that backup private because it contains the password.
The server may be reachable from other devices on the network.
**Disable** stops Seraphine from connecting and leaves the OBS server running.
To turn the server off, use **Tools → WebSocket Server Settings** in OBS.

For manual setup, enable WebSocket in OBS and enter its port (default `4455`) and password in Seraphine.
If automatic setup is active, choose **Manual setup** first.
Select the local folder where OBS writes videos and click **Save and connect**.
Manual passwords last only for the current session.

Automatic recording is off by default and requires OBS to be running.
When enabled, Seraphine starts recording once it confirms that you are playing, during loading or in the game.
It skips Practice Tool, champion select, spectator sessions and replays.
If the client has not reported the mode, Seraphine checks once in game and alerts you if the mode is still unclear.
It keeps recording through a game reconnect and requests a stop five seconds after the match ends.
If OBS accepts the request and reports that it is starting but has not confirmed recording after five seconds, Seraphine shows a waiting message.
It waits up to 30 seconds from acceptance while the connection and match still agree.
If confirmation times out or the recording can no longer be identified, check OBS and stop it manually if needed.

Your hotkeys still work.
You can still record a Practice Tool session manually in OBS.
Seraphine leaves an existing recording under your control, and stopping manually prevents another automatic start for that match.
If you want to start a separate recording at the end of a match, wait until the previous recording has stopped in OBS.
OBS cannot target a specific recording when it receives a stop request.
If the OBS connection drops, you change connection settings or you exit Seraphine during a recording, check OBS and stop manually if needed.

With automatic renaming enabled, a confirmed match produces a name like `2026-12-16 13-58-35 [Ranked Solo Duo] [Victory] Yasuo 12-3-8 32m05s.mkv`.
Turn off **Rename with champion, result and KDA** before recording to keep the original filename.
Seraphine also keeps the original name if it cannot verify a single game, loses recording continuity, detects split files, or cannot rule out automatic remuxing.

The integration is off by default and connects only to OBS on this computer.
Automatic linking uses files reported by OBS directly inside the selected folder.
The app never scans your video folders, overwrites a video or changes its contents.
The local index lives in `recordings/library.sqlite3` under the Seraphine configuration folder and contains file information, match IDs, a hashed account identifier and any verified naming data.
Before playback, Seraphine checks the folder, file identity, size and modification time again.

## Review a recording

Open **Media library** in the sidebar and choose a recording, or select **Add video** to index a local file without renaming it.
If you keep **Media library** open while queuing, you can keep watching through champion select.
Teammate and opponent histories load in the background. Open **Game Information** whenever you want to see them.
**Choose a library folder** changes the view without changing where OBS saves recordings.
Local profiles share the current operating system user's configuration.

For offline review, run `.\Seraphine.exe --review` from the Windows installation folder, `/Applications/Seraphine.app/Contents/MacOS/Seraphine --review` on macOS or `python main.py --review` from source.
This opens the library without starting the League, OBS or update listeners.
Quit Seraphine first (**Quit** in the menu of the tray icon if the close button only hides the window); while it runs, the command only shows its window.

### Find a recording

Use the lists above the recordings to show only one champion, only victories or defeats, or only one game mode.
The three lists can be combined with each other and with the search box, and the number behind each name is how many entries it has with the choices in the other two lists, whatever the search box says.
They also work on **Clips** and **Favorites**; **Clear filter** resets all three.

Seraphine knows the champion and result of a recording that it renamed after the game.
For your recordings that kept their original names, it looks them up while the League client is open, you are signed in to the same account and **Media library** is on screen.
The filters leave out recordings whose game the client no longer returns, and other videos you added yourself.

### Playback controls

A video opened from **Recordings** starts paused.
Click the progress bar under the video to jump to a place, or drag along it to look through the recording.
The marks above the bar are game events, the ones below it are your notes and clips.

| Action | Control |
| --- | --- |
| Play or pause | **Space**, or click the video. |
| Jump back or forward | **Left** / **Right** move 1 second. The buttons next to Play move 1 or 5 seconds, including in full screen. Hold **Ctrl** for 30 seconds, **Shift** for 1 minute, or **Ctrl+Alt** for 5 minutes. **Backspace** goes to the start. |
| Go one picture back or forward | **D** / **F**. |
| Change the volume | **Up** / **Down**, the mouse wheel over the video, or the slider. **M** mutes. Seraphine remembers the volume. |
| Change playback speed | **X** slower, **C** faster, **Z** back to 1× and again to the last speed. The list offers **0.25×**, **0.5×**, **0.75×**, **1×**, **1.5×** and **2×**. |
| Full screen | **Enter**, or double-click the video. **Esc** also leaves it. The controls hide after 2.5 seconds and come back when you move the mouse. |
| Repeat a part | **[** sets its start and **]** its end. **\\** turns the repeat off and on. |
| Go to the previous or next event, note or clip | **Shift+Page Up** / **Shift+Page Down**. |
| Add this picture to the favorites | **P**. |
| Adjust automatic event markers | The **−1 s** and **+1 s** buttons in the **Estimated event timing** row shift only this game's markers. Playback stays at the same position. |

On macOS, press **Command** in place of **Ctrl** and **Option** in place of **Alt**.
On a Mac keyboard, Backspace is the **Delete** key, and **Fn+Up** / **Fn+Down** are Page Up / Page Down.
While you edit a note, these keys type text.
When the game starts loading, playback pauses and exits full screen. The recording stays open at the same position.
Choose **System player** if the built-in player cannot play or seek through the recording.

### Events, notes and clips

While recording, Seraphine uses its existing [Live Client data](https://developer.riotgames.com/docs/lol#live-client-data-api) to estimate event times.
Personal kills, deaths and assists require an identifiable player.
Objectives are game-wide.
Pauses are excluded and gaps in observation can leave missing events, particularly near the end of a recording.
One continuous recording can link to several games if each has a separate observed time range for the same account and server.
Manually added videos and recordings made before event tracking can still use notes and clips.

- Select an event to start playback up to four seconds before it happened.
  Use **Reset event timing** to undo marker adjustments.
- Use **Add note** to record a decision, or **Save clip** to set its start and end.
  Select a note on the timeline and type directly in the text box below the list.
  Click **Save** to keep your changes.
  Use **Edit** to change the tag, time, **Mistake**, **Favorite** or clip range.
  To delete the selected note and any clip attached to it, click the trash icon beside **Edit** and confirm.
  The original recording stays on disk.
  **Play clips** plays clips from this recording.
  **Play these clips** plays the current page in order using the original files.
  Clips store time ranges and do not render a new video.
- Check **Mistake** and reuse a tag to compare the last ten annotated games with the preceding ten.
  Each game counts once per tag, including when you saved several clips.
  For manually added videos, each file counts as one game.
- Use **Export timeline as subtitles** to save an SRT file with event names and tags.
  Private note text stays out of subtitles.

### Share a recording or clip

Open **Share video** in the player and check the selected range.
Select **Entire original recording** only if you intend to share the full file with its original sound and metadata.
For a saved range, optionally remove audio and choose **Save clip as MP4**.
Clip export requires a local FFmpeg build with the fd input protocol and libx264.
It writes a new file and never substitutes the full recording for a failed export.

Preview the result before copying the file or publishing a link.
**Same Wi-Fi** serves only the selected video over unencrypted HTTP on the chosen private network for up to ten minutes.
Anyone on that subnet with the link can download it, so use a trusted network and stop sharing or close the dialog when finished.
**Nextcloud link** needs your own HTTPS server, user ID and app password.
Uploading creates a separate file and requests a read-only link with a seven-day expiry and an optional password, subject to server policy.
Revoking the link leaves the remote file in your account.
If an upload is interrupted or you close the window, check the server for remaining files and links.
During link creation or revocation, wait for Nextcloud to reply before closing.
If a profile change or shutdown interrupts confirmation, check the local log for the generated filename and use it to find the file in Nextcloud.
The QR code is generated locally.

### Limit storage used by OBS recordings

In the connected app, open **Media library → Storage cleanup**, choose a limit and preview the files before enabling it.
The limit is off by default, applies to the selected profile and folder and counts indexed video sizes, including protected files.
Saving the limit does not move any videos immediately.
After a verified automatic recording ends, the oldest eligible automatic recordings move to system Trash first.
The newest recording, imports, manual or unverified videos, files shared across games or profiles and recordings with notes, favorites, clips or timing edits are protected.
Protected files can keep usage above the limit.
Moving a file to Trash removes its library record and may not free disk space until Trash is emptied.
If cleanup reports an interrupted move, check the `Seraphine-Recovery-` folder in the recording directory before resuming.

### Delete a recording

In **Media library → Recordings**, choose **Delete** on the recording's row and check the full path.
If you want to keep your notes, choose **Cancel** and use **Back up this profile** first.

- Leave the box unchecked to keep the original video.
- To remove the video too, check **Also move the original video to the Recycle Bin** on Windows or **Also move the original video to the Trash** on macOS.
  If Seraphine cannot verify the file, you can still remove the library entry.

Choose **Delete** to confirm.
This permanently removes the recording's notes, clip ranges, favorites, event markers, timing adjustments and links to **every game in that file**.
Other recordings and exported backups stay intact.
Restoring a video from the Recycle Bin or Trash alone does not restore its library data.

### Moving a library

Use **Back up this profile** for a JSON export of finalized recordings in the selected folder, including notes, tags, time ranges and the account hash.
Keep that file private and copy the videos separately with their filenames intact.
On the destination, choose the new folder and **Restore a backup into this folder**.
Restoration checks filenames, sizes and up to 192 KiB sampled from each file.
Changes outside the sampled regions can go undetected.
Missing or changed files are skipped, and existing local edits take precedence.
A backup can preserve notes for an unavailable file, but those notes cannot be automatically relinked if no sample was available at export.
For a complete local snapshot including pending rename jobs, close Seraphine and copy the entire `recordings` directory from its configuration folder.

## What this fork changes 🔧
> For readers who care about the internals, or who come from upstream.
- **Native macOS support** uses the [platform helpers](app/common/platform.py) to locate the app bundle and connect to the client.
  Some window controls are specific to Windows.
- **PySide6 migration**: the UI framework moved from PyQt5 to PySide6 + [PySide6-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets).
- **Platform-aware self-update**: the built-in updater reads this repository's [Releases](https://github.com/Ezeki3lRchy/Seraphine/releases) and downloads only the installer that matches your OS (`.dmg` on macOS, `.7z` on Windows) — it never pushes the other platform's package to you. Updates are checked at start-up and then once an hour while Seraphine keeps running (in the packaged app with **Download updates automatically** on; not during a game), and can also be checked manually from Settings. In the packaged app a new version is **downloaded, verified (SHA-256) and prepared in the background** (never while you are in champ select or in a game), with its progress shown on the Settings "Check for updates now" card and in a small info bar you can close without stopping the download; when champion select or a game begins, the background updater pauses downloading, verification and Windows unpacking. Afterwards it resumes the download where possible, rechecks the complete file and restarts unpacking if needed. Windows unpacks large files in small chunks to limit peak memory use. Once it is ready the card's button becomes **Restart to update**. Seraphine then only asks you to restart ("Restart now" / "Later"); a prepared update survives a restart of the app and is offered again without downloading. On Windows, when you are exactly one version behind, Seraphine downloads only the changed files after checking that they fit your install; if they do not, or anything about that smaller download fails, it downloads the full package instead. Installing an update on Windows backs up and copies only the files that actually changed, so it is quicker. If applying the update fails (for example a file is locked), the previous version is restored and relaunched, and Seraphine offers to retry with the already downloaded package. Releases that are not newer than the running version or carry no SHA-256 digest, and installs in a folder Seraphine cannot write to, use the update dialog instead. Turn off **Download updates automatically** in Settings to always get the old update dialog. Versions up to 1.4.5 cannot update themselves on Windows (their "Update and Restart" button is disabled), so download a newer release once by hand.
- **Automatic release**: pushing a `VERSION` bump to `main` makes [GitHub Actions](.github/workflows/release.yml) build `Seraphine.7z` (Windows) and `Seraphine.dmg` (macOS) and publish both in one Release, so installed copies on both platforms offer the update on their next start.
- **One-command releases**: [`release_mac.sh`](release_mac.sh) and [`release_win.ps1`](release_win.ps1) handle the whole flow by hand — bump version → build the `.dmg` / `.7z` → verify → publish a GitHub Release.
- In **Game Information**, each player's **account level** appears below their name, even when they switch champions.
  The **M** badge on the portrait shows the selected champion's mastery level when available.
  Hover over it to see the exact mastery points.
- **Filter history by mode** in **Settings → Match history** limits player cards in Game Information to matches in the current queue.
  In Solo/Duo and Flex, the recent games list stays empty if the loaded history contains no game in that queue.
  Other filtered queues fall back to the most recent games across modes.
- **Score** on a player card or in **Career → Overview** describes recent performance in the displayed sample of matched 5v5 games.
  Hover over the score to see the number of rated games and the contributions from KDA, wins, damage dealt and taken, healing, CS per minute, gold, kill participation and vision.
  The [scoring rules](https://github.com/LeagueAkari/LeagueAkari/blob/4a4ff006869a9ca11f806ba7c48c515f6441fad8/src/shared/data-adapter/analysis/player/aggregate/akari.ts) come from League Akari under the [MIT license](app/resource/licenses/LeagueAkari.txt).
  Recent KDA and win rate are calculated over the rated games, so the score can differ from an average of individual scores.
  A player can have tags even when the game records lack enough information for a score.
- **Player tags** show CS per minute, shares of team damage dealt and taken, enemy missing pings, vision and other available stats.
  Hover over a tag or the extra count to see the evidence.
  **Last teammate** and **Last opponent** require the same most recent match in both unfiltered histories and known teams.
  **Met before** indicates a shared match when the last-game relationship is unconfirmed.
  **Streamer privacy** hides these relationship tags.
  In **Career**, hover over a match score or the dots beside it for that game's performance and tags.
  A star marks a match leader, and the tooltip distinguishes a team leader from a match leader.
  MVP and SVP go to the highest-ranked player on each side of a complete 5v5 result, using the winning and losing sides respectively.
  Remakes and aborted matches receive neither award.
- **Match score**: every match row and the match detail page show an OP.GG-style 0–10 score next to the MVP / SVP / rank badge. Ranked games (Solo/Duo, Flex) are scored by a small model fitted to OP.GG's real scores (ported from [lol-friends-ladder](https://github.com/ignaciomigliaro/lol-friends-ladder); about 0.3 average error on its held-out games). It needs each game's result from Riot's match server, one extra request per game. Other modes, and ranked games whose result can't be fetched, use Seraphine's own formula (kill participation, damage, KDA, damage taken, gold, vision).
- **Insight tags**: each player card on the lobby / champ select / in-game page shows small tags — **Main champion** when the picked champion is the player's top mastery champion (100k+ points) or at least 40% of their recent games (4+ games), and a **win / loss streak** tag from 3 games in a row. Hover a tag to see why it is shown.
- **Live item value** ranks all players together by the total cost of their held items, highest first, and marks your champion with **You**.
  The game info panel and the optional **Item value overlay** show the difference between the teams’ equipment totals over time.
  Each 30-second candle shows the first, highest, lowest and last observed difference in that interval.
  Above zero your team leads, and below zero the enemy leads.
  Spectators see blue minus red.
  Seraphine records the chart during the match using Riot’s Live Client Data API (`127.0.0.1:2999`).
  Unspent gold is excluded and enemy items reflect the last scoreboard update.
  Arena and TFT are skipped.
  Enable the overlay under **Overlays → Item value overlay** for borderless or windowed play.
  You can move it, adjust its opacity or lock it to pass clicks through to the game.
- **Cooldown ledger** (off by default; turn it on in *Overlays → Cooldown ledger*, and set its size there with *Cooldown ledger size*): on Summoner's Rift, a separate small panel with one row per enemy (top, jungle, mid, bottom, support) and a cell for each of their abilities (Q W E R), both summoner spells and up to three items with an active (plus Teleport on the top row when the top laner does not carry it). When you see an enemy use one of them, click its cell to start a timer of its usual cooldown: Q W E R count down the seconds left, spells and items show the game time they come back; a second click cancels it. **You start every timer yourself; nothing is detected.** The times are rough: they use the enemy's level and items as last seen in the game's Live Client Data API, and runes, stacks and cooldown refunds are not counted. Ability, summoner spell and item cooldowns come from Riot's Data Dragon and the game client's data (via CommunityDragon), skill orders from OP.GG, rebuilt once per patch; the app refreshes the skill orders of the enemies in your game from OP.GG in the background. An enemy who carries Flash and has the Inspiration rune tree also gets a **Hexflash** cell next to the summoner spells (20 s, counted down in seconds, separate from the Flash timer); the game only tells the app the rune tree, not the rune, so the cell is there whether or not they took Hextech Flashtraption. An ability or spell with charges (Smite, Vel'Koz W, Caitlyn W) times one charge coming back. Abilities without a fixed cooldown (passives, toggles, and Veigar W, whose cooldown shrinks with his stacks) have no timer. The panel takes clicks and never takes focus from the game; its lock corner is the same lock as the item value overlay (unlocked = drag it). It is hidden in every other mode.
- **Play style view**: the Career page has an **Overview / Play style** switch. Play style breaks down this season's sample (the same games the Performance panel uses, no extra requests: up to 200 on non-CN servers, up to 150 on CN) into games, win rate, KDA, play time and champion pool; per-minute damage / CS / gold / vision and kill participation; position share; main-champion and top-3 / top-5 focus; blue vs red side; champion classes; weekday and hour-of-day activity; and the recent games' average score with MVP / SVP counts. Filter by All / Solo/Duo / Flex; hover any number for how it is computed.
- **Champions view**: a third Career switch item, **Champions**, lists this season's games per champion — games with a win / loss bar, win rate, KDA with average K / D / A, kill participation, average score (ranked games), lane lead (share of games ahead of the lane opponent in gold and XP after laning), damage per minute and team share, vision and wards, CS and gold per game and per minute, and multi-kills — under an *All champions* total. Click a column to sort, click a champion to see the same figures against each lane opponent. Same sample and queue filter as Play style; Arena is left out. On the client's own match list fallback (no full game data) matchups, score, lane lead and kill participation are not available.
- **Season statistics** in Career use up to 200 games from Riot's match service outside China or up to 150 games through Tencent SGP in China.
  If those sources are unavailable, Seraphine can use the League client's shorter history.
- **Both teams in custom lobbies**: in a custom game lobby the game info page already loads both teams — your team under **Ally**, the other team under **Enemy** (a spectator sees Team 1 / Team 2). Bots and spectators are skipped, players who join or switch teams update the page, and only newly joined players are looked up.
- **Jungle routes**. In **Game Information → Enemy** or **Ally**, click the jungler’s map card. It appears for players with the jungle role or Smite when their identity and history are available. Once the game starts, whoever took Smite is the jungler. The card opens on the champion that player is on now. Outside China, if none of the recent games is on it, Seraphine looks through the player’s last 100 games for it. If there is still none, the card says so, such as **No Lee Sin · others: 7 games**, and shows the other champions. In ranked champion select Seraphine reads which teammate has which role and champion from the client and its chat room. When it cannot tell, it picks the teammate who most likely jungles from recent games, mastery, the picked champion and the Flash key. The card then says **Likely jungler** or **Possible jungler**, and sometimes two teammates get one. It updates when the jungler locks a champion and is checked when the game loads. In ranked games you usually see the enemy card after loading starts. The card uses recent completed jungle games on Summoner’s Rift. It loads one timeline per eligible game in the background and reuses those timelines across the three views.
  - **Opening paths** groups games by map side, champion and estimated opening camp. Switch minutes or click an area to narrow the games. Numbers identify individual games. A × means the player earned a kill or assist in that area during the indicated period.
  - **By game** shows minute samples through 14:00. Click a marker or a timestamp to inspect it. Dashed lines show the order of samples. Gaps and visits to base break the line. The 1:00 position can suggest a camp, but it cannot establish which monsters were killed or in what order.
  - **Objectives** compares the player’s first takedown and the team’s first dragon, grubs, Herald and Baron within 30 minutes. Pick a game, then click an event through 14:00 to return to its map. Missing times do not enter the medians. The report shows historical activity and does not track the jungler in the current match. The original analysis was adapted from League Akari (MIT).
- **Premade groups and saved notes**: on the game info page, players who were on the same team in at least 5 of their recent loaded games are marked as one premade group, and a party the client reports is always shown. Your note on a saved player shows on their card. Ported from League Akari (MIT).
- **Match history filters**: on the Career page, filter by result, time range, champion, position and the players a game was played with; *Clean samples* keeps matched games of 10 minutes or more without remakes, aborted games or bot games. Ported from League Akari (MIT).
- **Post-game and chat automation** (all off by default, on the *Automation* page): auto honor, auto play again, auto matchmaking, auto reply while Away, and an ARAM message that says which side your team is on. Ported from League Akari (MIT).
- **Saved players**: click the star next to a player's name on the Career or Search page to save them; the **Saved players** page in the sidebar lists them (up to 100) with their last-seen rank and LP and a short note of your own, and a click opens that player's Career page without typing their Riot ID.
  Drag rows to reorder, filter by name or note.
  When you open the list, Seraphine asks the League client for the current rank and LP of the saved players on the connected server; reopening it within 10 minutes shows the ranks it already got.
  For a saved player the client cannot answer for (the client is closed, or the player is on another server), Seraphine sends the Riot ID and region to OP.GG when the region is known and no LP is stored yet.
  OP.GG's LP is used only when its rank is the stored rank, because its data can be older.
  The list is stored on this computer only (`saved_players.json` next to `config.json`) and stays readable with the client closed; a player whose region is known then opens from OP.GG, any other player needs the client, and a player the current client cannot load (another server, or a deleted account) keeps their last known name.
- **Saved players → Graph** shows who played on the same team in at least two distinct matches, including teammates you have not saved.
  Open the graph with the League client connected to check the last 20 matches per saved player on that server.
  It skips Arena, bot games, custom games and remakes.
  Switch between **Matches together** and **Days together** (local dates), select a player to see all their repeat teammates, or select a line to see the pair's shared matches and other teammates in those games.
  The graph shows up to 12 players and 16 links at a time and does not assume that teammates queued together.
  **Refresh** checks again, and **Stop** or leaving the graph stops loading.
  Checks pause during matchmaking, champion select and play.
  Each player's recent team rosters, names, IDs and match dates stay on this computer in `saved_players.teams` next to the list so you can reopen the graph offline.
  Removing a saved player deletes their own sample, although they can still appear in another saved player's matches.
- **LP beside every rank**: in **Career**, the Solo/Duo and Flex rank cards show LP beside this season's peak and last season's rank, such as "Grandmaster 812 LP".
  Open a match to see each player's current rank and LP under their name, such as "Diamond II 80 LP".
  On the **Game Information** page, each player's card shows the LP beside their peak and last-season rank too.
  A narrow window shortens the rank names ("D2 80 LP"), never the LP.
  The peak and last-season LP come from OP.GG, because the League client gives only the names of these two ranks.
  If the player is at that rank now with more LP than OP.GG's number, the card shows the current LP.
  When OP.GG has not recorded the peak rank itself, the card shows the best LP on record: "Diamond I 45+ LP" means at least 45 LP at that rank, and "Diamond I (D2 80 LP)" means that the highest rank on record is Diamond II 80 LP.
  The records are OP.GG's, the player's current rank and, once OP.GG has given the start of its season record, the ranks Seraphine stored on this computer since then.
  Hover the peak to see which case applies.
  Only the rank name is shown when there is no such record.
  For the peak and last-season LP, Seraphine sends OP.GG the Riot ID and region of the player you open in Career and of each player shown on the Game Information page.
  CN servers and Ranked 5s have no OP.GG data, so they show peak LP only while the player is at the peak rank, and no last-season LP.
- **Average rank per game**: each row of the Career match list shows the game's average rank (emblem, tier and division) under its stats, as OP.GG does. It is the rank at the time of the game, from OP.GG; where OP.GG has none (e.g. CN servers), Seraphine uses the ranks it recorded when the game started, or an estimate from the players' current ranks, marked with "≈". Flex games use flex ranks, all other queues Solo/Duo ranks; unranked players are left out.
- **Match timeline**: under the graphs on a game's *Graphs* view, a timeline card shows the game's kills and objectives against game time, lined up with the graph above: one row with the kills, deaths and assists of the player last picked in the graph (by default you), drawn as the other champion's icon; one row with every champion kill, blue side above the line and red below; and one row with dragons, barons, heralds, voidgrubs, Atakhan, towers and inhibitors. Hover a marker for the time, who was involved and the two teams' gold difference at that moment. It uses the match timeline the graphs already load, so it costs no extra requests.
- **Game settings page**: change League's in-game settings before a game, lock them, and [keep, export and import several sets](#change-leagues-in-game-settings).
  The League client replaces the game's settings with each account's own copy when you log in, and the lock stops that.
  Settings that Seraphine does not know stay in the files as they are.
- **One Seraphine at a time**: starting Seraphine again shows the window that is already open, also when it was minimized or, on Windows, in the tray.
  On a Mac, open a window that is in the tray from the menu of the tray icon.
- **Launch at startup**: a switch in *Settings → General*, off by default. When on, Seraphine starts when you log in to the computer (Windows: a per-user entry under the registry's `Run` key, no admin rights; macOS: a per-user LaunchAgent). It works in the packaged app only; from source the switch shows "Not available". Turn on *Silently start* as well to have it start in the tray.
- **Quiet ready check** (Windows, off by default): the League client brings its own window to the front when a match is found, and no outside program can stop that. With the switch on the *Auto accept* card (on the *Automation* page) turned on, Seraphine minimizes the client right after, so the window you were using gets the focus back; you still see the client for a moment. The client comes back when champion select starts, or if the match could not be accepted automatically, and a client you were already looking at is left alone.
- **Redesigned tooltips**: hover tips (items, runes, scores, charts) use a themed card that follows light / dark mode instead of the plain native tooltip.
- **Faster start-up and browsing**: cached icons skip the request queue, the connector initialises in parallel, and match details are fetched once and reused.
- **Five interface languages** cover the settings, match history, OP.GG builds, overlays and update prompts, including rank names and relative times.
- **Keeps running after an error**: an unexpected error shows a notice with *Copy details* instead of closing the app, a failed connection to the game client is retried from the waiting screen, and champ select always follows the newest event.
- **Player pages with the client closed**: with no League client connected, the Career page shows players of non-Chinese servers with data from OP.GG.
  Type a Riot ID as name#tag in the search field on the Career page, choose the region in the box next to it and press Enter.
  The page shows the rank cards, the newest 20 games with OP.GG's own scores, and all ten players of a game when you open its row.
  Seraphine remembers the last account you signed in with on a non-Chinese server: the Career page opens it the first time you go there with the client closed, and **Back to me** returns to it.
  A saved player opens from OP.GG when Seraphine knows their region.
  It stores the region when you save or open a player while a client of a non-Chinese server is connected, and uses your remembered account's region for a player saved in an earlier version.
  Saving a player on a page from OP.GG stores that page's region.
  Looking a player up does not update OP.GG's data, and the page header says when OP.GG last updated the player.
  To update, choose **Open on OP.GG**, press Update on that web page, then press **Refresh** in Seraphine.
  Limits: no Chinese servers; at most 20 games, with no **Load more**; no **Build** or **Graphs** tab; no details for Arena games; no **Recent teammates** and no **Played with** filter; boots in the role-quest slot are not shown; a game's MVP / SVP badge shows only when the player had the best score of the whole game, or after you open the game's row; no **Tier graph** except for your remembered account and a saved player opened from the **Saved players** page; saving a new player other than your own remembered account needs the client.
  The Play style and Champions views count only the listed games of this season.
  The Performance panel compares the listed games with the season's ranked win rate from the rank.
  Seraphine sends the Riot ID and region of each player you open to OP.GG, and OP.GG's id of a game when you open its row.
  It downloads item, rune, spell and champion data and their icons from CommunityDragon.
  It saves the remembered account (name, tag, region and player id) and the last lookup region in `config.json`, and copies of the game data in the `static` folder next to it.
  **Settings → General → Delete cache** removes those copies.

## After an unexpected exit

If the last session ended without a clean shutdown, the next normal launch of the same version shows a one-time notice.
It lists the version, platform and **previous start time** in UTC.
A forced quit or power loss can leave the same trace, so the notice does not identify a cause.
**Open log folder** opens the local logs for inspection.
Dismiss the notice with ×.
The session file in the configuration folder contains only these three fields and is removed on a clean exit.
This check never reads or uploads logs and collects no memory dump.
Offline review, version checks and self-tests leave the session file alone.

## FAQ 🧐

### Q: Will using Seraphine get my account banned 😨?
Seraphine uses the League client API, Live Client Data and external services for different features.
The app cannot guarantee that an account will avoid penalties.
See the [disclaimer](#disclaimer) below.

### Q: What if I really do get banned?
Appeal, or wait it out 😭

### Q: On macOS it says "can't be opened because the developer cannot be verified" / "is damaged" — what now?
That's Gatekeeper quarantining an unsigned app. Run `xattr -cr /Applications/Seraphine.app` to clear it (see [Getting started](#getting-started-)).

### Q: Seraphine can't find the League of Legends client on macOS?
It scans `/Applications/League of Legends.app` and `~/Applications/League of Legends.app` automatically. If it's installed elsewhere, set the client path manually in Settings (point it at the `.app` bundle).

### Why does a player have a rank but no recent games?

Seraphine loads rank and history separately.
Check **Settings → Match history → Filter history by mode** and compare the player's recent games in **Career**.
A filtered ranked history with no matches and a failed history request can both leave the list empty.
With no games to summarize, the card can show **Recent 0.00 KDA** even for an active player.

With the client closed, the rank and the games on a Career page both come from OP.GG.
The list is then empty when OP.GG lists no recent games for the player or the request for the games failed, and the page says which.
If OP.GG's data is old, choose **Open on OP.GG**, press Update on that web page, then press **Refresh** in Seraphine.

### Where can I see a champion's win rate?

Open **Career → Champions** and select the queue you want to review.
The figures cover the available season sample, which may be shorter than the player's full history.

### What should I report if the client disconnects or crashes?

Include the Seraphine version, operating system and the action immediately before the problem.
Omit client tokens, passwords and player identifiers from screenshots or logs.
The packaged macOS app writes logs under `~/Library/Application Support/Seraphine/log/` by default, outside the signed application.

## Building it yourself 📂

### Windows (`.7z`)
Use Python 3.12 to create a virtual environment for the build.
The build uses the versions pinned in [requirements-build.txt](requirements-build.txt) and [requirements.txt](requirements.txt).

```powershell
python -m venv .build-venv-win
.\.build-venv-win\Scripts\Activate.ps1
python -m pip install -r requirements-build.txt
```
[`requirements-build.txt`](requirements-build.txt) is [`requirements.txt`](requirements.txt) plus the pinned PyInstaller; it is also what the CI builds install.
Build with [`Seraphine.win.spec`](Seraphine.win.spec) (the counterpart of macOS [`Seraphine.spec`](Seraphine.spec): EXE with `logo.ico`, keeps the Windows-only `fix_lcu_window.exe`, bundles `app/resource` as datas):
```powershell
pyinstaller --noconfirm Seraphine.win.spec
```
The output is in `dist\Seraphine\`. PyInstaller 6.x produces an `_internal\` layout (`Seraphine.exe` at the root, the rest under `_internal\`) — that's fine: `main.py` does `os.chdir` to `_MEIPASS` (= `_internal`) at startup and the resources are bundled there, so the relative paths resolve.

Finally, generate a root-level `filelist.txt` (and `filemanifest.txt`, the sha256 and size of every listed file) and pack `dist\Seraphine\*` with **files at the archive root** (no nested top folder) into `Seraphine.7z`, satisfying the **in-place updater** contract (with the package's `filemanifest.txt` it first checks every file against the install and skips the ones that are already identical; it backs up the files it will replace, merges the new files over the install folder and verifies their hashes — restoring the backup if either fails — then deletes files listed in the old `filelist.txt` that the new package no longer contains; a package without `filelist.txt` is refused, one without `filemanifest.txt` is installed as before). This step is [`tools/pack_win.ps1`](tools/pack_win.ps1) (shared by [`release_win.ps1`](release_win.ps1) below and the `build_windows` workflow): it packs with native 7-Zip when installed (`-Packer auto`; CI uses `-Packer 7z`), otherwise with `py7zr`. Then check that the archive extracts with `py7zr` (what the installed app uses) to exactly the build:
```powershell
.\tools\pack_win.ps1 -DistDir dist\Seraphine -Out dist\Seraphine.7z -Python python -Packer auto
python tools\check_archive.py dist\Seraphine.7z dist\Seraphine
```

### macOS (`.dmg`)
[make_mac.sh](make_mac.sh) uses the `venv` directory at the repository root and verifies both bundle version fields against `VERSION` before creating the disk image.

```shell
python3.12 -m venv venv
venv/bin/python -m pip install -r requirements-build.txt
./make_mac.sh
```
The script uses [`Seraphine.spec`](Seraphine.spec) to build `Seraphine.app` and produces `dist/Seraphine.dmg` with an `/Applications` drag target (unsigned).

### Updating translations

Run `python tools/update_translations.py` to refresh the Qt catalogs, including the game modes and shared controls.
Edit the `.ts` files under `app/resource/i18n` in Qt Linguist (`pyside6-linguist`), preserving placeholders such as `%1` and `{version}`.
Run `python tools/update_translations.py --compile` and include both the changed `.ts` sources and compiled `.qm` files in your commit.

### One-command macOS release (maintainers)
[release_mac.sh](release_mac.sh) bumps the version, builds and verifies the app, then pushes the commit and publishes the disk image using your GitHub CLI login.
In the release examples, replace `X.Y.Z` with the intended version and supply your release notes.

```shell
./release_mac.sh X.Y.Z --notes-file NOTES.md --push
```
Use `--dry-run` to preview every step without changing anything.

### One-command Windows release (maintainers)
[release_win.ps1](release_win.ps1) builds and checks the archive, tests upgrades from the previous Windows package with each supported updater, and runs the frozen app's `--version` and `--selftest` checks.
It publishes the package before its manifest and removes any obsolete delta when replacing a package.
Only the automatic release workflow builds a new delta.
Use `-Venv` for the environment created above and `-Push` when creating a release from a new version commit.

```powershell
.\release_win.ps1 X.Y.Z -NotesFile NOTES.md -Venv .\.build-venv-win -Push
```
Both platforms share one release per version.
If the target version is already in `app/common/config.py`, the script skips the version bump.
It creates a release if needed or uploads to the existing one.

Use one version tag for both platforms so each updater sees the same latest release.
For a local rehearsal, read the current version from the repository.

```powershell
$version = python tools/read_version.py
.\release_win.ps1 $version -DryRun -Venv .\.build-venv-win
```

The rehearsal builds, packs and tests the current version without bumping it, pushing or publishing.
It reads release data and downloads the previous Windows package for the update test.
When authenticated, it uses `gh api --paginate --slurp` for read-only release lookups. Use a GitHub CLI version that supports both options.
Otherwise it uses local tags for dependency versions and the public GitHub API for the previous package.
Use `-NoManifest` only when deliberately building without a manifest.

**Automatic alternative:** you don't have to run the script at all. Change `VERSION` in `app/common/config.py`, commit and push to `main`; the `release` workflow ([`.github/workflows/release.yml`](.github/workflows/release.yml)) builds `Seraphine.7z` and `Seraphine.dmg` and publishes them as that version's Release (or uploads them onto the Release if it already exists). A file the Release already has is not built again, so it does nothing when both are there. Running it by hand (`gh workflow run release.yml`) fills in whichever file the current version's Release is missing.

The automatic release (`release.yml`) builds beside the tests and publishes each part only when its own checks pass: the Windows package after its tests, its build and an update test over the previous release; the macOS package after its tests and build; the Windows delta (changed files only, for users exactly one version behind) only with the Windows package and after its own equivalence and update checks — a failed delta never holds back the full package. If a release's update code misbehaves in the field: delete the `.delta` asset (every client takes the full package), set `noDelta` / `noResume` in `document/ver.json`, or set `"noManifest": true` in `tools/release_flags.json` in the next release's version-bump commit.

Windows verifies full updates in parallel on three previous installations. One keeps its manifest, one has none, and one has a mismatching manifest. If the previous release shipped without a manifest, only the first case applies. The delta job checks that the previous version plus the delta reproduces the full package before installation. Both jobs also exercise the new app’s unpacker.

### Build without publishing

Run [build_windows.yml](.github/workflows/build_windows.yml) or [build_macos.yml](.github/workflows/build_macos.yml) manually in GitHub Actions.
Choose a ref that already contains the requested `VERSION`.
Pushing a version change to `main` triggers the separate release workflow.
Download the `Seraphine-win-X.Y.Z` or `Seraphine-mac-X.Y.Z` artifact from the completed build.

## Riot disclaimer 📢
Seraphine is not endorsed by Riot Games and does not reflect the views or opinions of Riot Games or anyone officially involved in producing or managing Riot Games properties. Riot Games and all associated properties are trademarks or registered trademarks of Riot Games, Inc.

## Disclaimer
This program consists of source code open-sourced on GitHub and the binaries uploaded to Releases or official groups. This section aims to give users a fuller, more detailed understanding of the program and its possible risks, so they can make an informed risk assessment before and during use.

1. The program's purpose is to provide **out-of-game** assistance for a better experience. We do not encourage or support anything that violates Riot's or Tencent's rules, or that could make the game environment unfair.
2. The implementation complies with the [Riot Policies](https://developer.riotgames.com/policies/general), and the features comply with the requirements of the *League of Legends* game-plugin convention.
3. Seraphine reads game data through the League client and related services.
   The Game settings page changes the game's settings files (`PersistedSettings.json`, `game.cfg` and `input.ini`) when you save, import or restore, and can make them read-only.
   With the client open, it also changes the settings of your account.
   OBS setup can enable the local WebSocket server with your confirmation.
4. We do our best to keep the program and the game client stable, but during specific game environments and Riot/Tencent service updates (e.g. anti-cheat or other protection updates), using the program may negatively affect your experience, such as client crashes or account bans.
5. You bear all consequences of using this program. We are not responsible for any direct or indirect loss arising from its use. When deciding to use it, you should fully consider and bear all resulting risks and consequences yourself.
6. We reserve the right to amend this disclaimer at any time; please check this page periodically for the latest information.

Before using this program, please make sure you have **read**, **understood**, and **agreed to** the terms above; and please follow the relevant game rules to help keep the environment healthy and fair.

## References 👀

### Projects to check before an update

Thanks to the maintainers who share their code, documentation and product experience.
Start with the changes since the last comparison, then check the linked Seraphine modules for anything worth adopting.

<!-- reference-probe:start -->

| Project | What to review in Seraphine | Where to check for updates |
| --- | --- | --- |
| [League Akari](https://github.com/LeagueAkari/LeagueAkari) | [History filters](app/lol/history_filter.py), [premade detection](app/lol/premade.py) and [automation](app/lol/automation.py) include MIT-licensed ports, with champion select, match analysis and client tools also worth comparing. | [Changes since v1.5.1](https://github.com/LeagueAkari/LeagueAkari/compare/v1.5.1...dev) · [Releases](https://github.com/LeagueAkari/LeagueAkari/releases) · [License](https://github.com/LeagueAkari/LeagueAkari/blob/v1.5.1/LICENSE) |
| [Outplayed](https://www.overwolf.com/app/overwolf-outplayed) | Compare public product behavior for [OBS recording](app/lol/recordings.py), the [media library](app/view/media_interface.py), clip sharing and storage limits. | [Release notes from v180 onward](https://support.overwolf.com/support/solutions/articles/9000304979-outplayed-release-notes) · [Sharing FAQ](https://support.overwolf.com/support/solutions/articles/9000284628-outplayed-sharing-clips-faq) |
| [Zzaphkiel/Seraphine](https://github.com/Zzaphkiel/Seraphine) | Check the original project's client connection, tool integration and earlier behavior. | [Commits](https://github.com/Zzaphkiel/Seraphine/commits) |
| [Community LCU and Riot Client API docs](https://github.com/KebsCS/lcu-and-riotclient-api) | Verify paths, parameters and response fields in the [client connector](app/lol/connector.py) after a client update. | [Documentation changes](https://github.com/KebsCS/lcu-and-riotclient-api/commits) · [Riot developer docs](https://developer.riotgames.com/docs/lol) |
| [CommunityDragon](https://www.communitydragon.org/docs/assets) | Check [champions, items and icons](app/lol/static_source.py) for asset path and format changes. | [Assets by patch](https://raw.communitydragon.org/) |
| [OBS WebSocket](https://github.com/obsproject/obs-websocket) | Check recording start and stop events, output paths and reconnect behavior. | [Protocol](https://github.com/obsproject/obs-websocket/blob/master/docs/generated/protocol.md) · [Releases](https://github.com/obsproject/obs-studio/releases) |
| [fix-lcu-window](https://github.com/LeagueTavern/fix-lcu-window) | Check fixes for a shrunken client window and scaling issues on Windows. | [Commits](https://github.com/LeagueTavern/fix-lcu-window/commits) |
| [OBS Studio](https://github.com/obsproject/obs-studio) | Follow the bundled WebSocket server, recording formats and encoder changes in current OBS builds. | [Releases](https://github.com/obsproject/obs-studio/releases) |

<details>
<summary>Other projects on the watch list</summary>

These are research leads from [League Akari's references](https://github.com/LeagueAkari/LeagueAkari/blob/v1.5.1/README.md#4-references), without any dependency on their code.

| Project | What to compare | History |
| --- | --- | --- |
| [Pengu Loader](https://github.com/PenguLoader/PenguLoader) | Compatibility notes following League client changes. | [Commits](https://github.com/PenguLoader/PenguLoader/commits) |
| [Joi](https://github.com/watchingfun/Joi) | How a companion app organizes different tools. | [Commits](https://github.com/watchingfun/Joi/commits) |
| [vscode-league-respawn-timer](https://github.com/LeagueTavern/vscode-league-respawn-timer) | Small, optional game status displays. | [Commits](https://github.com/LeagueTavern/vscode-league-respawn-timer/commits) |
| [LeaguePrank](https://github.com/LeagueTavern/LeaguePrank) | Optional interface customization. | [Commits](https://github.com/LeagueTavern/LeaguePrank/commits) |

</details>

<!-- reference-probe:end -->

Before porting code, check the license at the chosen revision and [Riot policies](https://developer.riotgames.com/policies/general), keep the required notices, and record the source commit and regression tests in the change.
The table gives public starting points for manual comparison.
The probe keeps your reviewed revisions locally.

#### Check for changes

Run `python3 tools/reference_probe.py check` from the project root before planning a release.
The [probe](tools/reference_probe.py) reads only the project links in the two tables above and checks public GitHub releases and default branches, Outplayed release notes and the latest CommunityDragon asset version.
Review `latest.md`, `roadmap.md` and `technical-review.md` under `docs/ideas/reference-updates/`.
The [matching rules](tools/reference_ideas.py) propose checks against local code and keep existing decisions separate.
Use `python3 tools/reference_probe.py accept <scan-id>` after reviewing the report to advance successful sources.
The optional `python3 tools/reference_probe.py link-docs` adds local links to existing, ignored planning notes once.
Use `check --review-current outplayed` or `check --review-current LeagueAkari/LeagueAkari` to look for ideas in an existing release, even if its version has not changed.
The first ordinary check records observations for review and makes no claims about release dates.
The report flags partial checks and carries forward past evidence.
For a candidate worth discussing, `python3 tools/reference_probe.py add-to-backlog REF-diagnostics` appends one row with a saved source and acceptance test to an existing, ignored seven-column `docs/ideas/feature-backlog.md`.
Replace `REF-diagnostics` with the selected ID from `roadmap.md`.
Mark its status `paused`, `declined` or `released` in that backlog to exclude it from future suggestions.
Reports stay local and the probe never installs updates, uploads notes or runs as part of the game.

### Development resources

- The GUI is built with [PySide6](https://doc.qt.io/qtforpython/) and [zhiyiYo/PyQt-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets); async work is bridged into the Qt event loop via [qasync](https://github.com/CabbageDevelopment/qasync).

- LCU API usage and references
  - https://riot-api-libraries.readthedocs.io/en/latest/lcu.html#lcu-explorer
  - https://hextechdocs.dev/tag/lcu/
  - https://developer.riotgames.com/docs/lol
  - https://www.mingweisamuel.com/lcu-schema/tool/#/

  and other excellent projects using the LCU API
  - https://github.com/KebsCS/KBotExt
  - https://github.com/XHXIAIEIN/LeagueCustomLobby
  - https://github.com/7rebux/league-tools

- Locking in-game settings
  - https://www.bilibili.com/video/BV1s84y1x7ub

- Fixing the infinite-spinner / shrunken-window bug
  - https://www.bilibili.com/video/BV1Cw41147iS
  - https://github.com/LeagueTavern/fix-lcu-window

- Ranked match score model (features and weights, MIT)
  - https://github.com/ignaciomigliaro/lol-friends-ladder

- Game assets
  - https://raw.communitydragon.org/latest/
  - https://github.com/CommunityDragon/Docs/blob/master/assets.md

- Fluent Icons
  - https://fluenticons.co/outlined
  - https://github.com/microsoft/fluentui-system-icons/blob/main/icons_regular.md

## Help us improve Seraphine 😘

After you browse match history in **Career**, you may see a one-time invitation to star Seraphine.
Choose **Open GitHub** to visit the project and decide there whether to select **Star**.
Choose **No thanks** or press **Esc** to dismiss it.
The invitation stays dismissed across updates as long as you keep your settings.

If you hit any bug or unexpected behavior, please open an [issue](https://github.com/Ezeki3lRchy/Seraphine/issues) (search first to see whether it's already been discussed). Feature requests and changes are equally welcome — [PRs](https://github.com/Ezeki3lRchy/Seraphine/pulls) are very welcome!

## Acknowledgments 🥳
- Thanks to the original [Zzaphkiel/Seraphine](https://github.com/Zzaphkiel/Seraphine) project and all of its contributors — this fork stands on their shoulders to do the cross-platform port.
  <p align='center'>
    <a href="https://github.com/Zzaphkiel/Seraphine/graphs/contributors">
      <img src="https://contrib.rocks/image?repo=Zzaphkiel/Seraphine">
    </a>
  </p>
- The ARAM champion buff numbers come from the [League of Legends Wiki](https://wiki.leagueoflegends.com/en-us/Module:ChampionData/data) ([CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/)), with multipliers converted to percentages. The data file `app/resource/aram/aram_buffs.json` stays under that license.

## License ⚖️
- For non-commercial use, Seraphine is licensed under [GPLv3](https://github.com/Ezeki3lRchy/Seraphine/blob/main/LICENSE).
- All commercial use of the code and binaries is prohibited.
