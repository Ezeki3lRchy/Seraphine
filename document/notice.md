# Seraphine (custom build)

Custom build with extra features. The source is public; source and compiled releases both live at https://github.com/Ezeki3lRchy/Seraphine (in-app updater download source).

## Changelog

<!--NEW-->

### v1.4.72
- In **Game Information** and **Career**, hover over **Score** to see which stats contributed to a player's recent score and how many matches counted.
- Player tags show CS per minute, damage dealt and taken, enemy missing pings, vision and more.
- **Last teammate** and **Last opponent** appear when both players have the same most recent match and their teams are known.
- Hover over a match score to see that player's performance and achievements in that game.
- In a completed 5v5, the highest-ranked player on the winning team gets MVP and the highest-ranked player on the losing team gets SVP.

### v1.4.71
- Fixed **Jungle routes** showing another champion than the one the jungler is playing. This happened when none of the player's recent games was on that champion, or when those games were all on the other side of the map.
- When none of the recent games is on that champion, Seraphine now looks through the player's last 100 games for it (outside China). If there is still none, the card says so, such as **No Lee Sin · others: 7 games**.
- Once a game starts, the jungler is whoever took Smite, also after two players swapped roles. Seraphine also compares each champion with the running game and corrects the card if they differ.

### v1.4.70
- **Media library** stays open as you queue, enter champion select and load into a game. Player histories still load in the background. When the game starts loading, the recording pauses at your current position.

### v1.4.69
- In ranked champion select, Seraphine now reads from the client and its chat room who has which role and champion. Each teammate's card then shows that teammate's own champion, and **Jungle routes** goes to the jungler without a guess. When the client does not give enough to tell, Seraphine guesses as before and the card says **Likely jungler** or **Possible jungler**. The guess now also looks at which key each player keeps Flash on.
- Fixed a card that kept showing an old champion when a teammate picked while the cards were still loading.
- **Game Information** loads faster outside China. Match histories now come from Riot's match server, several players at once, and the jungler is loaded first.

### v1.4.68
- **Jungle routes** now appear in ranked champion select, before the game starts. Ranked hides which teammate has which role, so Seraphine picks the teammate who most likely jungles from recent games, mastery and the picked champion. The card says **Likely jungler** or **Possible jungler**. It updates when the jungler locks a champion, and is checked when the game loads.
- Jungle routes load faster. They no longer wait for the other match history, and the first games show while the rest still load.
- When a ranked game starts loading, your teammates' cards now show the champions they picked.

### v1.4.67
- **Game Information** now shows LP beside each player's **Peak** and **Last season**, such as "Master 412 LP". Each has its own line, and a narrow column shortens the rank name ("GM 812 LP"), never the LP. The LP comes from OP.GG and appears a few seconds after the card.
- **Saved players** shows LP beside each rank. When you open the list, Seraphine fills in the current rank and LP of your saved players on the connected server.
- **My accounts** shows LP too, once the account's Career page has loaded in this version.
- On macOS, **Career** now also gets the LP of the peak and last season from OP.GG.

### v1.4.66
- Open a match in **Career** to see each player's LP beside their current rank, such as "Diamond II 80 LP".
- The **Peak** on the rank cards now shows LP in more cases. Before, the LP was hidden when OP.GG had recorded a different peak rank than League.
  "Diamond I 45+ LP" means at least 45 LP at that rank. "Diamond I (D2 80 LP)" means the highest rank on record is Diamond II 80 LP. Hover the peak for the reason.
- **Last season** on the rank cards shows LP too, when OP.GG has it.

### v1.4.65
- **Quick messages** now checks the selected Windows panel shortcut while League is in front, including when a shortcut notification goes missing. It retries registration after a temporary conflict.
- In a match, choose **Save and open in game** and switch back to League within 30 seconds to open the panel once, even when the shortcut is unavailable.
- You can open the panel while the game loads. Message buttons stay disabled until the game confirms that you are playing. Opening the panel never sends a message.

### v1.4.64
- Fixed Windows Quick messages shortcuts, including **Ctrl+Shift+F8**. One-click chat can now open the panel in custom and bot matches before both rosters are available. The panel shows when it is waiting to identify the local player.
- Removed the five-second delay between manual selections. Each click requests one message. Seraphine does not repeat or queue messages. Game chat rules still apply.

### v1.4.63
- **Quick messages → Shortcut action → One-click chat (experimental)** adds a clickable panel for up to 12 custom lines. Enable the shortcut separately and save. In a match, **Ctrl+Shift+F8** opens or closes the panel by default. Previewing it in settings never sends a message.
- A click requests one message through simulated keyboard input. Choose the channel and close chat first to avoid submitting a draft. Keep League in front. Game rules may restrict this input and delivery cannot be confirmed. Clicks during the five-second cooldown are ignored.
- **Copy next** remains the default. Existing shortcuts keep their previous behavior.

### v1.4.62
- **Quick messages** now follows Seraphine’s light, dark or system theme, even when the desktop uses a different theme.
- The preview, shortcut controls, selected text and **Save** button stay readable when you change the theme or accent color.

### v1.4.61
- Windows users can now get the 14 px text update for Career, Saved players, match details and settings.
- The main window keeps your chosen size and zoom level.

### v1.4.60
- At 100% zoom, player names in match rows, match statistics, Saved players details and settings descriptions use 14 px text.
- Long settings descriptions wrap within their cards.
- Your window size and zoom settings stay the same.

### v1.4.59
- Open **Quick messages** directly below **Game Information** in the sidebar to edit your messages and shortcut.
  With the shortcut enabled, **Ctrl+Shift+F8** by default copies one line during play. Paste it into chat and press Enter to send.
- The sidebar groups players, match tools and recordings. On shorter windows, dividers replace the group names to keep the controls in view.

### v1.4.58
- On Windows, **Start → My accounts → Log in** checks the selected account while Riot Client opens League. This reduces the wait when account details arrive late.
- The account list updates in place and shows the current step. A slow profile picture no longer delays the controls or the initial ready check.
- If Riot Client cannot confirm a previously used account, Seraphine warns you and sends no further launch request. If League opened automatically, check the account before playing.

### v1.4.57
- On **Game Information → Enemy** or **Ally**, click the jungler’s **Jungle routes** card to compare opening camps, review the first 14 minutes of each game and see when their team took objectives.
- The **Objectives** legend now wraps in narrow windows and with larger fonts. Each symbol stays beside its label, leaving the timeline and game list usable.
- The report uses completed matches. The 1:00 position suggests a starting camp, and dashed lines show the order of position samples.

### v1.4.56
- **Career → Advanced filters** combines results, roles and champions and lets you exclude matches.
  In a match timeline, choose **Review kills** for participants, location and damage when recorded.
- **Automation** can swap to a preferred ARAM bench champion.
  **Quick messages** copies a preset to the clipboard for you to paste and send.
  **Client tools** adds reward review, friend management and streamer privacy.
- **Media library** can export a selected range with FFmpeg, share a video on trusted Wi-Fi or publish a link through your own Nextcloud.
  Optional storage cleanup previews eligible automatic recordings and moves the oldest to Trash first.
- **OBS** now waits up to 30 seconds for a confirmed slow start while the recording still belongs to this match.
  Check OBS manually if the connection drops or the recording cannot be identified.
- After an unexpected exit, the next normal launch shows the previous start time, version and platform once.
  You can open the local log folder or dismiss the notice.
  No logs or memory dumps are sent.

### v1.4.55
- Open **Saved players → Graph** to see who played on the same team in at least two matches.
  Select a player or a link and compare **Matches together** with **Days together**.
- The graph checks up to 20 recent matches per saved player on the connected server and keeps the team records locally for offline viewing.
  Leaving the graph stops the check, and removing a saved player deletes their own sample.

### v1.4.54
- In **Game Information → Enemy** or **Ally**, click the jungler’s **Jungle routes** card to explore their recent games. Filter by side, champion and estimated opening camp, then select an area or a game number.
- **By game** shows the first 14 minutes of position samples, kills and assists. Dashed lines connect consecutive samples. Gaps and returns to base break the line. An uncertain starting camp stays unknown.
- **Objectives** shows when the jungler’s team first took a dragon, Void Grub, Rift Herald or Baron in the first 30 minutes of each game. Select an event through 14:00 to return to that game’s map. The report uses completed games and does not track live enemy positions.

### v1.4.53
- **Auto-record matches** now skips Practice Tool. You can still record practice sessions manually in OBS.
  If the client cannot confirm the game mode, Seraphine waits and lets you know.

### v1.4.52
- Choose **Start OBS via Steam** to open OBS Studio from your Steam library so Steam can track your hours.
  It sits next to **Start OBS** in the sidebar, tray menu and **Media library → OBS settings**.
  **Start OBS** still opens OBS directly.
- If you already opened OBS directly, finish your recording and exit OBS before starting it through Steam.
  Seraphine leaves your current session running.

### v1.4.51
- Choose **Start OBS** from the sidebar, the tray menu or **Media library → OBS settings**.
  On Windows, Seraphine can open OBS Studio directly from a Steam library without starting Steam.
  If prompted, select `obs64.exe` once.
  Use **Choose OBS program** in **OBS settings** to change that choice.
- You can start OBS without connecting it to Seraphine or turning on automatic recording.

### v1.4.50
- In **Media library**, select a note on the timeline, type directly below the list and click **Save** beside **Play clips**.
  Use **Edit** to change its tag, time, mistake, favorite or clip settings.
- Click the trash icon beside **Edit** to delete the selected note and its clip after confirmation.
  The recording stays on disk.
- **Left** and **Right** jump one second.
  The buttons beside Play jump one or five seconds in either direction, including in full screen.

### v1.4.49
- Starting with this version, the background updater pauses verification and Windows unpacking when champion select or a game begins. After the game, it reuses the downloaded data and verifies it again.
- On Windows, the updater unpacks large files in smaller chunks to reduce peak memory use. It waits for the unpacker to stop before cleaning up temporary files in the background.
- The update to 1.4.49 still runs through your installed version's updater. These changes take effect on the following update.

### v1.4.48
- Only one Seraphine runs at a time.
  When you start it again, the window that is already open comes to the front, also when it was minimized or, on Windows, in the tray.
- If the running Seraphine does not answer, a message tells you so, and no second one opens.
- **Quit** in the menu of the tray icon now ends Seraphine also when its window is in the tray.
  Before, Seraphine kept running in that case, and the next start opened another one.
- If you see more than one Seraphine icon in the tray, restart the computer before you update to this version, because a leftover Seraphine can block the update.

### v1.4.47
- The cooldown ledger uses less CPU during a game. Its timer redraws the panel only when a displayed time changes or a cooldown ends.
- The ledger now reads skill priorities from OP.GG without loading build icons. If one champion's data is missing, the others can still update.
- Seraphine shares one team lookup across the loading screen and the start of a match. If the first roster is incomplete, it checks again when the game begins.
- The Career page keeps up to 20 recently drawn match rows in its image cache and frees those images when you leave the page. Your match history and filters stay available.
- ARAM and Arena builds now load without waiting for the ranked position list.

### v1.4.46
- New on Windows: switch between your own Riot accounts with one click, under **Start → My accounts**.
  Add an account once with its user name and password, then click **Log in**.
  Seraphine closes the client, signs in to that account and opens League.
- The first time, Seraphine fills in the login page of the Riot Client for you and ticks **Stay signed in**.
  After that it brings back the saved sign-in, and it uses the password again only when Riot has ended that sign-in.
  If the Riot Client shows a picture puzzle or asks for a code, answer it there; Seraphine waits.
- User names, passwords and sign-ins are encrypted by Windows for your Windows user on this PC.
  **Remove from the list** deletes them.
- Seraphine does not switch during champion select or a game.
- To play with the same in-game settings on every account, turn on **Lock settings** on the **Game settings** page.
- This is a first version.
  If the login page is not filled in, sign in yourself in the Riot Client and Seraphine goes on from there.
  It does not work with the servers run by Tencent, which do not use the Riot Client.

### v1.4.45
- Seraphine's pages are sorted anew, so that each function is on the page where you use it.
  Your settings stay as they are.
- **Auxiliary Functions** is now three pages in the sidebar.
  **Automation** has everything Seraphine does by itself: accept, select, ban, matchmaking, reconnect, honor, play again and auto reply.
  **Overlays** has the item value overlay, the cooldown ledger and the options of the OP.GG window.
  **Client tools** has your profile, the practice lobby, spectating and the repairs of the League client.
- OBS is now in **Media library**: choose **OBS settings** there to connect OBS and to record matches automatically.
- **Back to Lobby** moved from the sidebar to **Client tools**.
- **Settings** has the options of Seraphine itself.
  The number of games and **Filter history by mode** are under **Match history**, and the log and the LCU API option are under **General**.
- The switch **Show tier in game information** is gone, because it had no effect.

### v1.4.44
- The recording player in **Media library** now has a progress bar and works as in PotPlayer with its default settings.
  Click the bar under the video to jump to a place, or drag along it to look through the recording.
- **Left** / **Right** jump 5 seconds, with **Ctrl** 30 seconds, with **Shift** 1 minute and with **Ctrl+Alt** 5 minutes.
  **Backspace** goes to the start, and **D** / **F** go one picture back or forward.
- **Enter** or a double click on the video turns full screen on and off, and **Esc** leaves it.
  The controls hide after 2.5 seconds and come back when you move the mouse.
  Seraphine leaves full screen when a game starts.
- The player has a volume slider.
  **Up** / **Down** and the mouse wheel change the volume, **M** mutes, and Seraphine remembers the volume.
- **X** / **C** make the video slower or faster, and **Z** goes back to 1×.
- **[** and **]** set the start and the end of a part to repeat, and **\\** turns the repeat off and on.
- **Shift+Page Up** / **Shift+Page Down** go to the previous or next event, note or clip, and **P** adds the picture to your favorites.
- On macOS, press **Command** in place of **Ctrl** and **Option** in place of **Alt**.

### v1.4.43
- New page **Game settings**: change League's in-game settings before a game starts, without opening Practice Tool.
  It has hotkeys and quick cast, game, camera, interface, sound and video settings, with League's own names.
  Press **Save** when you are done.
- It works with the League client open or closed, but not while a game is running.
  With the client open, a save also goes to your account.
- **Lock settings** makes the game's settings files read-only, so that the client and the game cannot change them.
  You can still change the settings in Seraphine while they are locked.
  It replaces **Lock config** on **Auxiliary Functions**, which locked only one of the three files.
- On **Copies and files** you can keep several sets of settings and switch between them, export them to a file and import a file.
  Before you use a copy or a file, Seraphine shows what will change, and it keeps an automatic copy of the files before each change.
  Your game settings backups from earlier versions are there too.

### v1.4.42
- Fixed high CPU use while the navigation on the left is expanded.
  Seraphine redrew your profile icon there without stopping, which could keep about one CPU core busy, also during a game.

### v1.4.41
- **Media library** can now show only the recordings you want.
  Choose a champion, victories or defeats, and a game mode in the three lists above the recordings.
  They also work on **Clips** and **Favorites**, together with the search box.
- Recordings that kept their original file names now show their champion, result and K/D/A too.
  Seraphine looks these up while the League client is open and **Media library** is on screen.
- The window now has four fixed sizes: 1280 × 720, 1440 × 810 (the default), 1600 × 900 and 1920 × 1080.
  Choose one in **Settings → Personalization → Window size**.
  You can no longer drag the window to another size or maximize it.
  With the navigation expanded, a 16:9 recording fills the player without black bars at every size.
- The button at the right end of each match row on **Career** is now as high as the row and easier to click.
- At the default size, **Game Information** shows all five players of a team side by side.
- You can now look up players with the League client closed.
  On **Career**, type a Riot ID as name#tag in the search field, choose the region in the box next to it and press Enter.
  Seraphine shows the player's rank and newest 20 games from OP.GG, and all ten players of a game when you open its row.
  OP.GG has no data for Chinese servers.
- Seraphine remembers the account you last signed in with on a server OP.GG covers, and shows it when you open **Career** without the client.
  Saved players with a known region open the same way.
- OP.GG's data can be old, and the page says when OP.GG last updated the player.
  Choose **Open on OP.GG**, press Update there, then press **Refresh** in Seraphine.
- With the client closed there is no **Build** or **Graphs** tab, no **Load more**, no details for Arena games, no **Recent teammates** and no **Played with** filter.
  **Tier graph** shows only for your remembered account and for a saved player opened from **Saved players**.
  A game's MVP / SVP badge shows when the player had the best score of the whole game, or after you open the game's row.
  Saving a new player other than your own remembered account needs the client.
- Fixed the average rank on match rows for servers outside China.
  Seraphine compared your game with the wrong time from OP.GG, so rows did not get OP.GG's average rank: most showed Seraphine's own estimate from the players' current ranks (marked ≈), and some showed the rank of another game.
  Seraphine looks the stored values up again.
- On macOS, a short tag such as #NA1 in a game's scoreboard is no longer cut off.

### v1.4.40
- Fixed the **Minimize to tray on close** switch in **Settings → General**.
  If you chose **Minimize** the first time you closed the window, the switch showed off after every restart, and turning it on was not saved.
  Seraphine keeps the choice you made before.

### v1.4.39
- **Career** now shows how many LP your season peak had, for example "Peak Grandmaster 812 LP".
  This works for **Ranked Solo/Duo** and **Ranked Flex**, for you and for players you look up.
  The number comes from OP.GG.
  If your current LP is higher than the OP.GG number, Seraphine shows your current LP.
- Chinese servers and Ranked 5s still show only the rank name, because OP.GG has no peak LP for them.

### v1.4.38
- Seraphine now reminds you to check your OBS recording settings the first time OBS connects.
  The wrong video encoder can make your game stutter while OBS records.
- Choose **Recording tips** in the reminder, or in **Settings → Functions → OBS recordings**, to see which encoder fits your graphics card.
  For example, choose NVENC for an NVIDIA card.
  Seraphine does not change these settings in OBS for you.

### v1.4.37
- **Auto select champion** and **Auto ban champion** now skip every champion that is already banned and use the next one in your list.
  If the champion you are showing gets banned, Seraphine shows the next one from your list.
  Auto ban also checks the champions banned during its delay, and sends one ban.
  **Game Information** keeps following your team's champions while Auto ban waits.
- **Completed before timeout** now also works for the first player of the blue team.
  A dodge while it waits no longer shows an error.
- When you lock a champion in a queue with roles, **OP.GG** shows the ranked build for your own role.
  Choosing a champion again after you change a filter, or after a failed load, now loads the right build.
- Fixed the **Set rune page** button in **OP.GG**, which did not change your rune page.
  Seraphine now makes the new page before it deletes the old one.
  If every page slot is in use, it deletes the old page first and puts it back if the new page fails.
- **ARAM** champion buffs are back.
  In ARAM champion select, rest the mouse on a teammate's portrait in **Game Information** to see them.
  The numbers come with Seraphine and are from the League of Legends Wiki.

### v1.4.36
- **Game Information** now shows each player's account level below their name.
  The mastery badge stays on the champion portrait, so you can see both at once.
- On narrow screens, **Career** and **Game Information** keep equipment, player names and match statistics separate.
  Long names and paths leave room for the actions in **Saved players**, **Settings** and **Auxiliary Functions**.
- Fixed blank numeric fields in expanded settings cards.
  You can now scroll through long notes in **Media library**.
- The main window and **OP.GG** fit shorter screens.
  The game version now appears in the **OP.GG** title bar to leave more room for filters.

### v1.4.35
- A match's **Graphs** view now has a **Timeline** card under the graph, on the same time axis.
  One row shows the kills, deaths and assists of the player last selected in the graph, by default you.
  One row shows every champion kill, with blue side above the line and red side below.
  One row shows dragons, barons, heralds, voidgrubs, Atakhan, towers and inhibitors.
  Hover a marker for the time, the players involved and the gold difference between the teams at that moment.
  It works for past games without a recording.

### v1.4.34
- After you browse match history in **Career**, you may see a one-time invitation to star Seraphine.
  Choose **Open GitHub** to visit the project, or **No thanks** to dismiss the invitation.
  Opening the project leaves the choice to star it to you.

### v1.4.33
- In **Media library → Recordings**, choose **Delete** beside a video to remove its library entry.
  The original stays on disk unless you select the Recycle Bin or Trash option.
  Confirming permanently removes the notes, clips, favorites, markers and game links for the entire recording.
  Use **Back up this profile** first if you want to keep this data.

### v1.4.32
- Fixed a duplicate OP.GG tier list request after a cancelled lookup.
  If a retry finishes before the earlier request closes, Seraphine now keeps the new result in the cache.
- On macOS, Finder now shows the same version as Seraphine.

### v1.4.31
- In **Settings → Functions → OBS recordings**, choose **Set up OBS** to use the recording folder and connection settings from OBS.
  If WebSocket is off, close OBS first.
  With your confirmation, Seraphine backs up the settings and enables the password-protected server.
  Other devices on your network may then be able to reach OBS.
  Automatic recording stays optional.
- **Start LOL Client** now uses the selected installation and reports missing launchers or permission errors.
  On Windows it supports both Tencent and Riot installations.
  If Riot Client asks you to play, select **Play** there.
- The connection bar pauses when hidden and resumes when you return to the waiting page.
- On Windows, **CMD** spectating now finds the game in both supported folder layouts.
  This mode requires spectator credentials from a Tencent server.
  On other servers, choose **LCU API**.
- Updated the network and archive libraries while preserving compatibility with older Windows updaters.

### v1.4.30
- The game info panel and **Item value overlay** now rank all ten players together by the value of their held items, highest first.
  A **You** badge follows your champion as the rankings change.
- The team lead chart shows how the difference changes over time.
  Each 30-second candle shows the opening, highest, lowest and closing values observed during that interval.
- Enable **Auxiliary Functions → Overlays → Item value overlay** in borderless or windowed mode.
  Enemy item values reflect the last known inventory, and unspent gold is excluded.

### v1.4.29
- In **Settings → Functions → OBS recordings**, select **Auto-record matches** and choose **Save and connect**.
  Keep OBS running to record your games automatically from loading until five seconds after the match ends.
- Automatic recording is off by default.
  Manual recordings stay under your control, and a manual stop prevents another automatic start for the same match.
- If the OBS connection drops, check OBS and stop the recording manually if needed.

### v1.4.28
- Link OBS recordings to your matches with your usual hotkeys.
  Enable **Settings → Functions → OBS recordings** to connect locally and choose whether to rename files with the champion, result and KDA.
- Open **Media library** to review videos offline, jump to estimated game events, and save notes, favorites and clips without changing the original videos.
- Compare recurring mistake tags across games, export timeline subtitles or back up your review data as JSON.

### v1.4.27
- Seraphine now supports Japanese, Korean and French alongside English and Simplified Chinese.
- Choose **Settings → Personalization → Language**, then restart Seraphine. New installations start in English. Updates keep your saved language.

### v1.4.26
- Career now shows the two-team scoreboard before player ranks arrive. Reopening a match can reuse ranks for up to one minute.
- Team information, OP.GG recommendations and match builds load independent data together and reuse duplicate icons.
- Settings and Auxiliary Functions now use tabs and load controls as you open them. Look under **Overlays** for item value and cooldowns, and under **Client** for config locking and backups.
- Improved status text contrast in dark mode and fixed an error when a page closes before its colors finish initializing.

### v1.4.25
- Game info: players who queue together are marked as a premade group (same group label and color). Two players count as premade when they were on the same team in at least 5 of the recent games the page already loads; a party the client reports is always shown. Arena games are not counted.
- Game info: your note on a saved player now shows on their card when you meet them, in the lobby, in champion select and in game.
- Career: filter the match history by result, time range, champion, position and the players a game was played with. **Clean samples** keeps only matched games of 10 minutes or more, without remakes, aborted games or bot games.
- New automations in Auxiliary Functions, all off by default: **Auto honor** (uses your votes after a game, party members first), **Auto play again** (back to the lobby after a game), **Auto matchmaking** (starts the queue when you lead an eligible lobby, with an optional automatic stop), **Auto reply** (answers friends' messages once while your status is Away) and **ARAM team side message** (tells you in champion select whether you are on the blue or red side).
- These features are ported from League Akari (MIT).

### v1.4.24
- Search opens the player's Career overview. Click a match to expand its scoreboard, build and graphs in place, or click again to collapse it.
- Switch queues with one click, including Arena and ARAM: Mayhem. Load older matches at the bottom of the list.
- The sidebar starts expanded with text labels. Search in the sidebar or tray focuses the player search box.

### v1.4.23
- The loading bar now moves at a steady speed while Seraphine waits for the League client, without pausing between sweeps.

### v1.4.22
- Game info: each player who jungles this game (jungle position or Smite, on either team) now gets a **Jungle** section: which camp they start on for each side and how often they start in the enemy jungle, how their first 14 minutes split between the top half, mid and the bottom half of the map, how often they gank at level 3 and 4, and how often their team takes the first dragon. It reads the timelines of their recent jungle games in the background (one client request per game) and shows the games on the champion they picked when there are any. The method is ported from League Akari.

### v1.4.21
- Career: each game's average rank is now kept on disk, so the match list shows it at once after a restart instead of looking it up again (about 9 client requests per game before).
- Icons: a failed icon download is no longer saved as a broken image; the icon is asked for again the next time it is shown.

### v1.4.20
- Updates: while Seraphine keeps running, it now checks for a new version once an hour (not during a game), downloads it in the background and asks you to restart. Before, it only checked when it started. This needs "Download updates automatically" on in Settings (it is on by default).

### v1.4.19
- Lock config (Auxiliary Functions -> Game) now works on Riot installs (servers other than CN), where the switch was greyed out. It makes the game's settings file read-only, so logging in to another account no longer replaces your key bindings, smart cast and other in-game settings.
- New **Game settings backups** card next to it: save the current in-game settings under a name and import them again later. Imports work only while the game is not running; the settings you had before an import are kept as "Before last import", so an import can be undone.

### v1.4.18
- Search: searching for a player now opens their Career page. The match list on the Search page still opens from the match history button on the Career page.

### v1.4.17
- Auto accept (Windows): new switch on the *Auto accept* card, off by default. When a match is found and the League client comes to the front, Seraphine minimizes it again, so the window you were using keeps the focus. The client still shows for a moment. It comes back when champion select starts, or if the match could not be accepted automatically.

### v1.4.16
- Settings: the moving bar on the "Check for updates now" card is smooth while an update is verified and unpacked (60 frames a second instead of about 21).

### v1.4.15
- Settings: new "Launch at startup" switch (General group, off by default). When on, Seraphine starts when you log in to the computer. It works in the packaged app only.
- Cooldown ledger: Hexflash has its own cell, so it can be timed while the Flash timer is running. The cell appears for enemies who carry Flash and use the Inspiration rune tree; the game does not show whether they took the rune itself, so some of them will not have it.

### v1.4.14
- Career match list: each game now shows its average rank (emblem, tier and division) under the stats, as OP.GG does. It is the rank at the time of the game, from OP.GG; where OP.GG has none, Seraphine uses the ranks it recorded when the game started, or an estimate from the players' current ranks, marked with "≈".

### v1.4.13
- The Career page appears much sooner: the match list shows right away, and each game's MVP / SVP badge, score, kill participation and the ten players fill in a moment later.
- Refreshing the Career page, or opening a player again, no longer downloads the full games already loaded.
- Seraphine uses much less CPU while it waits for the League client, while the client is open and while its window is hidden in the tray.

### v1.4.12
- Cooldown ledger: Smite (including Unleashed and Primal Smite) and abilities with charges, such as Vel'Koz W, Vi E and Caitlyn W, can now be clicked; their timer shows when one charge comes back.
- Cooldown ledger: Rakan E, Kalista E and Tahm Kench R can now be clicked too.
- New **Cooldown ledger size** setting (80 % to 200 %) makes the whole panel larger or smaller.
- The item value overlay and cooldown ledger settings moved to *Auxiliary Functions → Game*, and they can now be changed while the League client is not running.

### v1.4.11
- New **Cooldown ledger** (off by default; turn it on in *Settings → Cooldown ledger*): on Summoner's Rift, a small panel shows one row per enemy with their abilities, summoner spells and items with an active, and clicking a cell when you see it used starts a timer of its usual cooldown.
- You start every cooldown timer yourself and nothing is detected, so the times are approximate: they use the enemy's level and items as last seen.
- New **Saved players** page in the sidebar: click the star next to a player's name on the Career or Search page to save them, add a note of your own, and open their Career page later without typing their Riot ID (the list is stored on this computer only).
- From the next update on, Settings shows the download progress of an update, and a download interrupted by a game continues where it stopped once the game ends.
- From the next update on, Windows updates are smaller and quicker: when you are exactly one version behind, only the changed files are downloaded, and installing copies only the files that changed.
- Dragging rows to reorder them works again in the champion and client path lists.
- Unlocking the item value overlay makes it clickable again.

### v1.4.10
- Item value (overlay and panel) was far too low because it counted only each item's own combine cost, so completed items were heavily undercounted. It now uses each item's full price.

### v1.4.9
- Item value overlay: each lane now shows both players' item values next to the difference, the difference is written out in full when it fits, and small coloured marks show which column is yours and which is the enemy's.
- "Even" is gone from the item value overlay and panel: the actual difference is always shown (0 when exactly equal).
- Settings: the **Check now** button no longer has its label cut off.

### v1.4.8
- An unexpected error no longer closes Seraphine: a notice with **Copy details** appears and the app keeps running. If connecting to the game client fails, it goes back to the waiting screen and tries again instead of staying on a locked loading page.
- Champ select and game state follow the newest event, so a slow load can no longer overwrite what happened after it; champion icons stay correct after quick swaps.
- Fixed the **Send friend request** button, which always answered "Summoner not found". Creating or deleting a rune page, rerolling and creating a practice lobby are no longer repeated when the client is slow, and the *Change client* dialog no longer freezes on a client that does not answer.
- Updates: a download that GitHub provides no checksum for is refused (use *Manually Download* in that case); the macOS updater is more robust.
- Play style: the (?) help icons light up on hover.

### v1.4.7
- Complete Chinese interface: everything this build adds (Career views, match detail, OP.GG build page, item value, update prompts) is translated to Simplified Chinese.
- Rank tiers, relative times, game length and multi-kill / placement tags follow the interface language instead of staying English.

### v1.4.6
- Updates now download in the background (never during a game) and only ask you to restart. If an update cannot be applied, the previous version is restored and you are told. **Versions up to 1.4.5 cannot update themselves on Windows: download this release once by hand (Manually Download), after that it is automatic.**
- Champions: a third view on the Career page with this season's numbers per champion, expandable into lane matchups.
- Career season statistics (Performance, Play style, Champions) now cover the whole season on non-CN servers instead of the last ~20 games.
- Match detail rows and the Flex line use the small rank icons.

### v1.4.5
- Play style: the Career page has an **Overview / Play style** switch with season statistics — positions, champion focus, blue / red side, classes, activity by weekday and hour, and per-minute numbers.
- Live item value: during a game the game info page shows each lane's and each team's item value. An optional on-top overlay is under *Settings → Item value overlay* (borderless or windowed mode).
- Custom lobbies load both teams while you are still in the lobby.
- *Settings → Check now* checks for updates on demand.
- macOS builds are published automatically alongside Windows.

### v1.4.4
- Insight tags on the lobby / champ select / in-game player cards: a gold **Main champion** pill (top mastery with 100k+ points, or 40%+ of recent games) and win / loss streak pills. Hover a tag to see why it is shown.

### v1.4.3
- Performance card: the (?) help icons show their explanation as soon as you hover them, and light up on hover.
- Match rows: player names are larger and less truncated; the #TAG moved to the hover tooltip.

### v1.4.2
- History by mode: with *Filter history by mode* on, the lobby / champ select / in-game page only shows games from the mode you are in (Solo/Duo no longer lists Flex).
- Ranked score: Solo/Duo and Flex games are scored by a model fitted to OP.GG's real scores (about 0.3 average error on held-out games). Other modes keep Seraphine's own formula.

### v1.4.1
- Match score: every match row and the match detail page show a 0–10 score next to the MVP / SVP / rank badge.
- Redesigned hover tooltips: a themed card that follows light / dark mode.
- Faster start-up and browsing: cached icons skip the request queue, the connector initialises in parallel, match details are fetched once and reused.
- Releases and the in-app updater now use the main repository.

### v1.2.1
- Fix a macOS crash where the app froze on the splash screen after connecting to a running client (summoner-avatar `QPen` keyword-arg incompatibility under PySide6).
- If you're on the v1.2.0 macOS build, use **Update and Restart** to get this fix.

### v1.2.0 — First macOS build 🍎
- Now runs on macOS (Apple Silicon via Rosetta 2, and Intel) alongside Windows.
- Native `.dmg` build — drag to **Applications** and run; native top-left traffic-light window controls; in-app auto-update on macOS.
- Under the hood: migrated **PyQt5 → PySide6**; cross-platform **LCU connection** via the client lockfile. Windows builds are unaffected.
- First launch on macOS (unsigned build): run `xattr -cr /Applications/Seraphine.app` once, then open.

### v1.1.9
- Fix clipped "Provide feedback" button in settings (#13).

### v1.1.8
- Auto empty-ban: ban no champion on your ban turn (the "None" option).
- Open game detail when clicking a card in the game-info panel.
- Surface detail load failures instead of a silent blank.

### v1.1.7
- Rank tier / map / game-mode names follow system language (were forced Chinese).

### v1.1.6
- Lobby panel shows stats for any member count (including solo).
- Live refresh when lobby members join / leave.

### v1.1.5
- Lobby: show party/teammate recent matches + recent win rate in the game-info panel (#310).
