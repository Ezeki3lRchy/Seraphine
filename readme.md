<p align='center'>
  <!-- Hero is the upstream Seraphine wordmark, vendored into this repo (not hotlinked). Consider replacing it with a real macOS screenshot later — shot list in docs/screenshots/README.md. -->
  <img src="docs/screenshots/hero.png" alt="Seraphine" width="720">
</p>

<p align='center'>
  <b>Mature · Complete · Native — the League of Legends assistant for Mac players</b><br>
  Match history · champ-select automation · all 10 players in Solo/Duo, even in Streamer Mode · one-click OP.GG runes &amp; builds · ARAM buffs — everything you get on Windows, now on macOS
</p>

<div align="center">

  [![License](https://img.shields.io/github/license/Ezeki3lRchy/Seraphine?style=flat&label=License)](https://github.com/Ezeki3lRchy/Seraphine/blob/main/LICENSE)
  [![Forks](https://img.shields.io/github/forks/Ezeki3lRchy/Seraphine?style=flat&label=Forks)](https://github.com/Ezeki3lRchy/Seraphine/forks)
  [![Stars](https://img.shields.io/github/stars/Ezeki3lRchy/Seraphine?style=flat&label=Stars)](https://github.com/Ezeki3lRchy/Seraphine/stargazers)
  [![Release](https://img.shields.io/github/v/release/Ezeki3lRchy/Seraphine?style=flat&label=Release)](https://github.com/Ezeki3lRchy/Seraphine/releases/latest)

</div>

<p align='center'>
  <b>English</b> · <a href="readme.zh-CN.md">简体中文</a>
</p>

> This repository is a **cross-platform fork** of [Zzaphkiel/Seraphine](https://github.com/Zzaphkiel/Seraphine): it keeps all of the original features, migrates the UI from PyQt5 to **PySide6**, and adds **native macOS support** (`.app` / `.dmg` packaging and a platform-aware self-updater). Windows behavior matches upstream.

## Highlights ✨
- 🎮 **Champ select on autopilot**: auto-accept matches, auto-pick and auto-ban in champ select, auto-accept champion-swap requests.
- 🕵️ **All 10 players in Solo/Duo — even with Streamer Mode on**: ranked champ select hides your teammates' names, and Streamer Mode hides them from you as well. Seraphine still shows who they are, with rank, win rate and recent games, the moment champ select starts, and adds the five opponents as soon as the game loads.
- 📊 **Auto-scout every lobby**: the same player cards in normal queues, Flex, ARAM and custom games, plus on-demand lookups for any same-server summoner.
- 🧠 **One-click OP.GG runes &amp; builds**: auto-show tier lists, builds and skill order, apply runes in one click; ARAM champion buffs shown automatically.
- ⏱️ **In-game panels** include a team lead chart with a match-wide item value ranking and a cooldown ledger for enemy abilities, summoner spells (including Hexflash) and items.
  Click an ability, spell or item to start its timer.
  Both overlays are off by default.
- 📈 **OP.GG-style Career page**: a 0–10 score and the average rank of every game, play style and per-champion statistics for the season, and a list of saved players.
- 🍏 **Native macOS / Apple Silicon**: drag the `.dmg` and go, in-app **Update and Restart**, no Windows environment required.

<p align='center'>
  <a href="https://github.com/Ezeki3lRchy/Seraphine/releases/latest"><b>⬇️ Download for macOS / Windows</b></a>
</p>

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

### Choose the interface language

Seraphine starts in English on a fresh install and keeps your saved language when you update.
Open **Settings → Personalization → Language**, choose **English**, **简体中文**, **日本語**, **한국어** or **Français**, then restart Seraphine.
**Use system setting** follows your system language and falls back to English if it is unsupported.

Champion names and other text supplied by the League client may stay in the client’s language.

### Uninstalling Seraphine 😑
Delete the program folder, then remove the config directory for your platform:

| Platform | Config directory |
|----------|------------------|
| Windows | `%AppData%\Seraphine` |
| macOS | `~/Library/Application Support/Seraphine` |
| Linux | `~/.config/Seraphine` |

## Feature overview (work in progress) 🥰
- Match-history lookup (Teamfight Tactics not supported)
  - Look up summoners on the same server ✅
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
    - Show ARAM champion buff info automatically ✅
    - Show OPGG champion tier list automatically ✅
    - Show OPGG builds & skill order, set runes in one click ✅

  - Game features
    - Create a 5v5 custom practice lobby ✅
    - Spectate same-server players' live games ✅
    - Lock in-game settings ✅
    - Back up in-game settings and import them again ✅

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

## Link OBS recordings to your matches

1. If OBS has never run, open it once and exit completely.
2. In Seraphine, open **Settings → Functions → OBS recordings**.
   Select **Auto-record matches** for automatic start and stop, or leave it off to use your usual hotkeys.
   Choose **Set up OBS** and confirm.
   If the WebSocket server is off, close OBS before setup.
3. Start OBS and wait for **Connected** before starting a game.
   Keep both apps running until the match result is available.
4. In your own match details, choose **Review in Seraphine** beside **Copy game ID**.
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
It skips champion select, spectator sessions and replays.
It keeps recording through a game reconnect and requests a stop five seconds after the match ends.

Your hotkeys still work.
Seraphine leaves an existing recording under your control, and stopping manually prevents another automatic start for that match.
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

Open **Media library** in the sidebar, or start `Seraphine.exe --review` to use the same library offline without the game, OBS or update listeners.
Choose **Add video** to index an existing local file without renaming it.
The folder button changes the library view independently of where OBS saves recordings.
Local profiles share the Windows or macOS user's configuration and are accessible offline.

While recording, Seraphine uses its existing [Live Client data](https://developer.riotgames.com/docs/lol#live-client-data-api) to estimate event times.
Personal kills, deaths and assists require an identifiable player.
Objectives are game-wide.
Pauses are excluded and gaps in observation can leave missing events, particularly near the end of a recording.
One continuous recording can link to several games if each has a separate observed time range for the same account and server.
Manually added videos and recordings made before event tracking can still use notes and clips.

- Select an event to replay the preceding four seconds.
  Timing adjustments apply only to automatic markers for this game in this video.
- Use **Add note** to record a decision, or **Save clip** to set its start and end.
  **Play these clips** plays the current page in order using the original files.
  Clips store time ranges and do not render a new video.
- Check **Mistake** and reuse a tag to compare the last ten annotated games with the preceding ten.
  Each game counts once per tag, including when you saved several clips.
  For manually added videos, each file counts as one game.
- Use **Export timeline as subtitles** to save an SRT file with event names and tags.
  Private note text stays out of subtitles.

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
- **Native macOS support**: every Windows-only path (win32 / winreg / window handles) is funneled through a cross-platform shim in [`app/common/platform.py`](app/common/platform.py); on macOS it is implemented natively (Qt, `open`, app-bundle paths), while the Windows path is preserved byte-for-byte.
- **PySide6 migration**: the UI framework moved from PyQt5 to PySide6 + [PySide6-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets).
- **Platform-aware self-update**: the built-in updater reads this repository's [Releases](https://github.com/Ezeki3lRchy/Seraphine/releases) and downloads only the installer that matches your OS (`.dmg` on macOS, `.7z` on Windows) — it never pushes the other platform's package to you. Updates are checked at start-up and then once an hour while Seraphine keeps running (in the packaged app with **Download updates automatically** on; not during a game), and can also be checked manually from Settings. In the packaged app a new version is **downloaded, verified (SHA-256) and prepared in the background** (never while you are in champ select or in a game), with its progress shown on the Settings "Check for updates now" card and in a small info bar you can close without stopping the download; a download interrupted by a game continues where it stopped once the game ends. Once it is ready the card's button becomes **Restart to update**. Seraphine then only asks you to restart ("Restart now" / "Later"); a prepared update survives a restart of the app and is offered again without downloading. On Windows, when you are exactly one version behind, Seraphine downloads only the changed files after checking that they fit your install; if they do not, or anything about that smaller download fails, it downloads the full package instead. Installing an update on Windows backs up and copies only the files that actually changed, so it is quicker. If applying the update fails (for example a file is locked), the previous version is restored and relaunched, and Seraphine offers to retry with the already downloaded package. Releases that are not newer than the running version or carry no SHA-256 digest, and installs in a folder Seraphine cannot write to, use the update dialog instead. Turn off **Download updates automatically** in Settings to always get the old update dialog. Versions up to 1.4.5 cannot update themselves on Windows (their "Update and Restart" button is disabled), so download a newer release once by hand.
- **Automatic release**: pushing a `VERSION` bump to `main` makes [GitHub Actions](.github/workflows/release.yml) build `Seraphine.7z` (Windows) and `Seraphine.dmg` (macOS) and publish both in one Release, so installed copies on both platforms offer the update on their next start.
- **One-command releases**: [`release_mac.sh`](release_mac.sh) and [`release_win.ps1`](release_win.ps1) handle the whole flow by hand — bump version → build the `.dmg` / `.7z` → verify → publish a GitHub Release.
- **History by mode**: with *Settings → Functions → Filter history by mode* on, the lobby / champ select / in-game page only shows each player's games in the mode you are in (Solo/Duo shows Solo/Duo only, Flex shows Flex only, ARAM shows ARAM only, ...). A non-ranked mode a player has no recent games in falls back to their latest games.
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
  Enable the overlay under **Auxiliary Functions → Overlays → Item value overlay** for borderless or windowed play.
  You can move it, adjust its opacity or lock it to pass clicks through to the game.
- **Cooldown ledger** (off by default; turn it on in *Auxiliary Functions → Overlays → Cooldown ledger*, and set its size there with *Cooldown ledger size*): on Summoner's Rift, a separate small panel with one row per enemy (top, jungle, mid, bottom, support) and a cell for each of their abilities (Q W E R), both summoner spells and up to three items with an active (plus Teleport on the top row when the top laner does not carry it). When you see an enemy use one of them, click its cell to start a timer of its usual cooldown: Q W E R count down the seconds left, spells and items show the game time they come back; a second click cancels it. **You start every timer yourself; nothing is detected.** The times are rough: they use the enemy's level and items as last seen in the game's Live Client Data API, and runes, stacks and cooldown refunds are not counted. Ability, summoner spell and item cooldowns come from Riot's Data Dragon and the game client's data (via CommunityDragon), skill orders from OP.GG, rebuilt once per patch; the app refreshes the skill orders of the enemies in your game from OP.GG in the background. An enemy who carries Flash and has the Inspiration rune tree also gets a **Hexflash** cell next to the summoner spells (20 s, counted down in seconds, separate from the Flash timer); the game only tells the app the rune tree, not the rune, so the cell is there whether or not they took Hextech Flashtraption. An ability or spell with charges (Smite, Vel'Koz W, Caitlyn W) times one charge coming back. Abilities without a fixed cooldown (passives, toggles, and Veigar W, whose cooldown shrinks with his stacks) have no timer. The panel takes clicks and never takes focus from the game; its lock corner is the same lock as the item value overlay (unlocked = drag it). It is hidden in every other mode.
- **Play style view**: the Career page has an **Overview / Play style** switch. Play style breaks down this season's sample (the same games the Performance panel uses, no extra requests: up to 200 on non-CN servers, up to 150 on CN) into games, win rate, KDA, play time and champion pool; per-minute damage / CS / gold / vision and kill participation; position share; main-champion and top-3 / top-5 focus; blue vs red side; champion classes; weekday and hour-of-day activity; and the recent games' average score with MVP / SVP counts. Filter by All / Solo/Duo / Flex; hover any number for how it is computed.
- **Champions view**: a third Career switch item, **Champions**, lists this season's games per champion — games with a win / loss bar, win rate, KDA with average K / D / A, kill participation, average score (ranked games), lane lead (share of games ahead of the lane opponent in gold and XP after laning), damage per minute and team share, vision and wards, CS and gold per game and per minute, and multi-kills — under an *All champions* total. Click a column to sort, click a champion to see the same figures against each lane opponent. Same sample and queue filter as Play style; Arena is left out. On the client's own match list fallback (no full game data) matchups, score, lane lead and kill participation are not available.
- **Full-season Career statistics on non-CN servers**: the season sample behind Performance, Play style and Champions now comes from Riot's match server — up to 200 games of this season in a handful of requests — instead of the client's short local match list.
- **Both teams in custom lobbies**: in a custom game lobby the game info page already loads both teams — your team under **Ally**, the other team under **Enemy** (a spectator sees Team 1 / Team 2). Bots and spectators are skipped, players who join or switch teams update the page, and only newly joined players are looked up.
- **Jungle pathing**: on the game info page, each player who jungles this game (jungle position or Smite, on either team) gets a **Jungle** section, worked out from the timelines of their recent jungle games: which camp they start on for each side (and how often they start in the enemy jungle), how the first 14 minutes split between the top half, mid and the bottom half of the map, how often they gank at level 3 and 4, and how often their team takes the first dragon. It shows the games on the champion they picked when there are any, otherwise all their jungle games; one timeline request per game, loaded in the background. The method is ported from League Akari (MIT).
- **Premade groups and saved notes**: on the game info page, players who were on the same team in at least 5 of their recent loaded games are marked as one premade group, and a party the client reports is always shown. Your note on a saved player shows on their card. Ported from League Akari (MIT).
- **Match history filters**: on the Career page, filter by result, time range, champion, position and the players a game was played with; *Clean samples* keeps matched games of 10 minutes or more without remakes, aborted games or bot games. Ported from League Akari (MIT).
- **Post-game and chat automation** (all off by default, in *Auxiliary Functions*): auto honor, auto play again, auto matchmaking, auto reply while Away, and an ARAM message that says which side your team is on. Ported from League Akari (MIT).
- **Saved players**: click the star next to a player's name on the Career or Search page to save them; the **Saved players** page in the sidebar lists them (up to 100) with their last-seen rank and a short note of your own, and a click opens that player's Career page without typing their Riot ID. Drag rows to reorder, filter by name or note. The list is stored on this computer only (`saved_players.json` next to `config.json`) and stays readable with the client closed; opening a player needs the client, and a player the current client cannot load (another server, or a deleted account) keeps their last known name.
- **Average rank per game**: each row of the Career match list shows the game's average rank (emblem, tier and division) under its stats, as OP.GG does. It is the rank at the time of the game, from OP.GG; where OP.GG has none (e.g. CN servers), Seraphine uses the ranks it recorded when the game started, or an estimate from the players' current ranks, marked with "≈". Flex games use flex ranks, all other queues Solo/Duo ranks; unranked players are left out.
- **Keep your in-game settings across accounts**: the League client replaces the game's settings file (key bindings, smart cast, graphics, sound) with each account's own copy when you log in. *Auxiliary Functions → Client → Lock config* makes the file read-only so it is not replaced; it now also works on Riot installs (non-CN servers), where the switch used to be greyed out. *Game settings backups* next to it saves the current settings under a name and imports one again later (only while the game is not running; the settings you had before are kept as "Before last import", so an import can be undone). Backups are stored next to `config.json` in `game_settings/`.
- **Launch at startup**: a switch in *Settings → General*, off by default. When on, Seraphine starts when you log in to the computer (Windows: a per-user entry under the registry's `Run` key, no admin rights; macOS: a per-user LaunchAgent). It works in the packaged app only; from source the switch shows "Not available". Turn on *Silently start* as well to have it start in the tray.
- **Quiet ready check** (Windows, off by default): the League client brings its own window to the front when a match is found, and no outside program can stop that. With the switch on the *Auto accept* card (*Auxiliary Functions → Ban / Pick*) turned on, Seraphine minimizes the client right after, so the window you were using gets the focus back; you still see the client for a moment. The client comes back when champion select starts, or if the match could not be accepted automatically, and a client you were already looking at is left alone.
- **Redesigned tooltips**: hover tips (items, runes, scores, charts) use a themed card that follows light / dark mode instead of the plain native tooltip.
- **Faster start-up and browsing**: cached icons skip the request queue, the connector initialises in parallel, and match details are fetched once and reused.
- **Five interface languages** cover the settings, match history, OP.GG builds, overlays and update prompts, including rank names and relative times.
- **Keeps running after an error**: an unexpected error shows a notice with *Copy details* instead of closing the app, a failed connection to the game client is retried from the waiting screen, and champ select always follows the newest event.

## FAQ 🧐

### Q: Will using Seraphine get my account banned 😨?
The app's features are built **entirely** on the League of Legends client API (LCU). It does **not** read or tamper with the client, game files, code, or memory in any way (see the [Disclaimer](#disclaimer-) below). So using only Seraphine is very unlikely to get you banned — but there is **no guarantee**.

### Q: What if I really do get banned?
Appeal, or wait it out 😭

### Q: On macOS it says "can't be opened because the developer cannot be verified" / "is damaged" — what now?
That's Gatekeeper quarantining an unsigned app. Run `xattr -cr /Applications/Seraphine.app` to clear it (see [Getting started](#getting-started-)).

### Q: Seraphine can't find the League of Legends client on macOS?
It scans `/Applications/League of Legends.app` and `~/Applications/League of Legends.app` automatically. If it's installed elsewhere, set the client path manually in Settings (point it at the `.app` bundle).

### Q: Why can't the client connect / features don't work / the career page spins forever / match history is delayed?
All match-history data comes from the League client's own API; Seraphine just displays it. If something doesn't work or is delayed, the cause is almost always the League servers themselves — usually nothing to do with Seraphine.

### Q: Why don't you show total games / overall win rate for a specific mode or champion?
The League client doesn't expose that data — we can't do it 🥲

### Q: Why does the client crash sometimes?
We suspect the client can't handle certain HTTP requests (it shatters at a touch).

## Building it yourself 📂

### Windows (`.7z`)
Use Python 3.12 to create a virtual environment for the build.
The build requirements pin PySide6 6.12.0 and PyInstaller 6.x.
```powershell
python -m venv .build-venv-win
.build-venv-win\Scripts\activate
pip install -r requirements-build.txt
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
In your virtual environment install the build requirements, then run [`make_mac.sh`](make_mac.sh):
```shell
pip install -r requirements-build.txt
./make_mac.sh
```
The script uses [`Seraphine.spec`](Seraphine.spec) to build `Seraphine.app` and produces `dist/Seraphine.dmg` with an `/Applications` drag target (unsigned).

### Updating translations

Run `python tools/update_translations.py` to refresh the Qt catalogs, including the game modes and shared controls.
Edit the `.ts` files under `app/resource/i18n` in Qt Linguist (`pyside6-linguist`), preserving placeholders such as `%1` and `{version}`.
Run `python tools/update_translations.py --compile` and include both the changed `.ts` sources and compiled `.qm` files in your commit.

### One-command macOS release (maintainers)
[`release_mac.sh`](release_mac.sh) automates: bump `VERSION` → build the `.dmg` → verify the frozen build reports the new version → publish to this repo's Releases (`Ezeki3lRchy/Seraphine`, which the in-app updater reads), using your local `gh` login. `--push` is required: the release tag points at the bump commit, so it is pushed right before the release is created:
```shell
./release_mac.sh 1.2.3 --notes-file NOTES.md --push
```
Use `--dry-run` to preview every step without changing anything.

### One-command Windows release (maintainers)
[`release_win.ps1`](release_win.ps1) is the Windows counterpart of `release_mac.sh`: bump `VERSION` → build with `Seraphine.win.spec` → generate `filelist.txt` + `filemanifest.txt` and pack `Seraphine.7z` (native 7-Zip when installed, else `py7zr`) → check the archive extracts with `py7zr` to exactly the build → verify the frozen build's `--version` and `--selftest` → publish to this repo's Releases (`Ezeki3lRchy/Seraphine`) using your local `gh` login. Before publishing it installs the new package over the previous release with the updater of every version that can update itself (and the new one) and stops if any of them would not produce exactly the new build. A created release gets `Seraphine.7z` first and `Seraphine.filemanifest.txt` in a second upload; replacing an existing release's `Seraphine.7z` first removes that version's delta (`Seraphine-<base>-to-<version>.delta`), which only the automatic release workflow builds. When it creates the release from a new bump commit, `-Push` is required (the tag points at that commit, pushed right before the release is created):
```powershell
.\release_win.ps1 1.2.3 -NotesFile NOTES.md -Push
```
The two platforms use a **decoupled release** model: a **single Release** per version tag carries both `Seraphine.7z` (Windows) and `Seraphine.dmg` (macOS); the updater only reads `/releases/latest` and picks the asset matching the OS. So:
- if the version's Release already exists (e.g. macOS shipped it first), the script `gh release upload --clobber`s the `.7z` onto the existing Release and **skips** the `VERSION` bump (`config.py` already holds the target version);
- otherwise it creates the version's Release.

Never use a separate `-win`-style tag — it would steal "latest" and break the other platform's updater. `-DryRun` rehearses a release of the current `VERSION` end to end without publishing: it really builds, packs, checks the archive and runs the frozen exe, skips the version bump and every `gh` call, only warns about a dirty tree, and prints the push and publish it would do (`.\release_win.ps1 1.2.3 -DryRun -AllowDirty`, with `1.2.3` the current `VERSION`). `-NoManifest` packs without `filemanifest.txt` (escape hatch).

**Automatic alternative:** you don't have to run the script at all. Change `VERSION` in `app/common/config.py`, commit and push to `main`; the `release` workflow ([`.github/workflows/release.yml`](.github/workflows/release.yml)) builds `Seraphine.7z` and `Seraphine.dmg` and publishes them as that version's Release (or uploads them onto the Release if it already exists). A file the Release already has is not built again, so it does nothing when both are there. Running it by hand (`gh workflow run release.yml`) fills in whichever file the current version's Release is missing.

The automatic release (`release.yml`) builds beside the tests and publishes each part only when its own checks pass: the Windows package after its tests, its build and an update test over the previous release; the macOS package after its tests and build; the Windows delta (changed files only, for users exactly one version behind) only with the Windows package and after its own equivalence and update checks — a failed delta never holds back the full package. If a release's update code misbehaves in the field: delete the `.delta` asset (every client takes the full package), set `noDelta` / `noResume` in `document/ver.json`, or set `"noManifest": true` in `tools/release_flags.json` in the next release's version-bump commit.

To build without publishing, the `build-windows` and `build-macos` workflows ([`.github/workflows/build_windows.yml`](.github/workflows/build_windows.yml), [`.github/workflows/build_macos.yml`](.github/workflows/build_macos.yml), `workflow_dispatch`) run the same build / pack / verify steps on a hosted runner and publish nothing (for macOS, use `build_macos.yml`, `Seraphine-mac-X.Y.Z` and `Seraphine.dmg` below). Bump and push `VERSION` first, then:
```shell
gh workflow run build_windows.yml -f version=X.Y.Z
gh run download <run-id> -n Seraphine-win-X.Y.Z -D /tmp/win
gh release upload vX.Y.Z /tmp/win/Seraphine.7z --repo Ezeki3lRchy/Seraphine --clobber
```

## Riot disclaimer 📢
Seraphine is not endorsed by Riot Games and does not reflect the views or opinions of Riot Games or anyone officially involved in producing or managing Riot Games properties. Riot Games and all associated properties are trademarks or registered trademarks of Riot Games, Inc.

## Disclaimer 🛡️
This program consists of source code open-sourced on GitHub and the binaries uploaded to Releases or official groups. This section aims to give users a fuller, more detailed understanding of the program and its possible risks, so they can make an informed risk assessment before and during use.

1. The program's purpose is to provide **out-of-game** assistance for a better experience. We do not encourage or support anything that violates Riot's or Tencent's rules, or that could make the game environment unfair.
2. The implementation complies with the [Riot Policies](https://developer.riotgames.com/policies/general), and the features comply with the requirements of the *League of Legends* game-plugin convention.
3. The program is built on Riot's League Client Update (LCU) API. Its code and behavior contain no intrusive techniques, and in principle do not damage the integrity of the client or game — including, but not limited to, modifying client files or reading/writing game-process memory.
4. We do our best to keep the program and the game client stable, but during specific game environments and Riot/Tencent service updates (e.g. anti-cheat or other protection updates), using the program may negatively affect your experience, such as client crashes or account bans.
5. You bear all consequences of using this program. We are not responsible for any direct or indirect loss arising from its use. When deciding to use it, you should fully consider and bear all resulting risks and consequences yourself.
6. We reserve the right to amend this disclaimer at any time; please check this page periodically for the latest information.

Before using this program, please make sure you have **read**, **understood**, and **agreed to** the terms above; and please follow the relevant game rules to help keep the environment healthy and fair.

## References 👀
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
If you hit any bug or unexpected behavior, please open an [issue](https://github.com/Ezeki3lRchy/Seraphine/issues) (search first to see whether it's already been discussed). Feature requests and changes are equally welcome — [PRs](https://github.com/Ezeki3lRchy/Seraphine/pulls) are very welcome!

## Acknowledgments 🥳
- Thanks to the original [Zzaphkiel/Seraphine](https://github.com/Zzaphkiel/Seraphine) project and all of its contributors — this fork stands on their shoulders to do the cross-platform port.
  <p align='center'>
    <a href="https://github.com/Zzaphkiel/Seraphine/graphs/contributors">
      <img src="https://contrib.rocks/image?repo=Zzaphkiel/Seraphine">
    </a>
  </p>
- Thanks to [大乱斗之家](http://www.jddld.com) for the ARAM buff-info service.

## License ⚖️
- For non-commercial use, Seraphine is licensed under [GPLv3](https://github.com/Ezeki3lRchy/Seraphine/blob/main/LICENSE).
- All commercial use of the code and binaries is prohibited.
