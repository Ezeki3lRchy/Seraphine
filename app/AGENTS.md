<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-06-06 | Updated: 2026-06-06 -->

# app

## Purpose
The application package: all of Seraphine's logic. Splits into LCU/SGP/data access
(`lol/`), reusable Qt widgets (`components/`), top-level windows/interfaces (`view/`),
shared infrastructure (`common/`), and static assets (`resource/`).

## Subdirectories
| Directory | Purpose |
|-----------|---------|
| `lol/` | LoL data layer: LCU + SGP connector, champion/ARAM data, opgg client, the OP.GG player pages and the Community Dragon game data used while no client is connected (`opgg_source.py`, `static_source.py`), process listener (see `lol/AGENTS.md`) |
| `common/` | Shared infra: config, logging, icons, stylesheets, the `SignalBus`, updater, utils (see `common/AGENTS.md`) |
| `components/` | Reusable PySide6-Fluent-Widgets widgets (avatars, champion icons, message boxes, setting cards, …) (see `components/AGENTS.md`) |
| `view/` | Top-level windows and tabbed interfaces (career, game info, search, settings, opgg) (see `view/AGENTS.md`) |
| `resource/` | Static assets — `i18n/` translations, `icons/`, `images/`, `qss/` (dark+light QSS), `bin/`. Not documented per-file |

## For AI Agents

### Working In This Directory
- Layering: `view/` composes `components/`, both driven by `lol/` (data) and `common/`
  (config/signals/styles). Keep that direction — don't import `view` from `lol`.
- Cross-component communication goes through `common/signals.py` (`SignalBus`), not direct
  references between interfaces.
- Resource lookups are `__file__`-relative (e.g. `resource/icons/*.svg`) and, in a frozen build,
  resolve inside PyInstaller 6's `_internal\` onedir layout (`main.py` chdirs to `_MEIPASS`,
  where the specs bundle `app/resource/`); keep new resources listed in the specs' datas.

### Performance log
- `common/perf_log.py` is an opt-in performance log for a measuring session, off unless `config.json` under `config_dir()` holds `"Debug": {"PerfLog": true}` (`cfg.perfLog`, no settings card, read once while `MainWindow` is built, so a change needs a restart).
- Off, it creates no file or directory and every hook returns at once; on, each run writes its own `<config_dir()>/perf/perf-YYYYmmdd-HHMMSS.jsonl` (one JSON object per line, flushed after each line, never the app log), and a write failure turns it off for the rest of the run after one line in the app log.
- Its hooks are one call each: in `lol/connector.py` the request semaphores (`perf_log.semaphore`, which times the wait), `trace_configs=perf_log.traceConfigs(host)` on the LCU, Riot Client, Tencent SGP and match server sessions, the websocket dispatch, "connect" at the end of `start()`, "disconnect" in `close()`, and `probeReady` / `probeMatchHistoryViaSgp`; in `view/main_window.py` `perf_log.start(self)`, the gameflow phase, the painted lobby members and the probe after the allies are shown in champ select; and the "shown" milestones in `view/game_info_interface.py`, `view/career_interface.py` and `view/search_interface.py`, whose game tab click is also a "look", like the start of each Career load (`CareerInterface.updateInterface`, a "load" look).
- A line never holds a request path, query string, puuid, summoner id, game id, Riot ID or name: a request is written as its endpoint class from `perf_log.CLASSES` (add a pattern when the connector calls a new endpoint family), and the probe writes key names only.
- The probe looks up the match server and the token once, then asks Riot's match server for up to 4 other allies' latest 11 games at the same time, once per champ select, outside China and never in a game, and stops for the rest of the run as soon as a 403 or 429 arrives, also when a game start cancels the rest of the group.
- `python tools/perf_report.py [--events] <perf-*.jsonl> ...` summarises the files; the tests are `tests/test_perf_log.py` and `tests/test_perf_report.py`.
- The My accounts login markers contain only fixed stage names. The report measures elapsed seconds from each click. `opened` means the League process was detected. Client connection and the first visible Career data have separate events.

### Request slots
- Every `@retry` call in `lol/connector.py` waits on the semaphore of its `lane`: `history` (the default, `connector.semaphore`, sized by `cfg.apiConcurrencyNumber`), `state` (champ-select actions and client-state reads such as `selectChampion`, `acceptMatchMaking`, `getChampSelectSession`) on `connector.stateSemaphore`, and `icon` (the icon and splash getters) on `connector.iconSemaphore`; the `*Quietly` methods and the match server lookups use `connector.semaphore` directly.
- `start()` makes `stateSemaphore` and `iconSemaphore` the same object as `semaphore` unless `config.json` under `config_dir()` holds `"Debug": {"SeparateSlots": true}` (`cfg.separateSlots`, no settings card, read by each `start()`, so a change needs a restart), in which case each is its own one-slot semaphore from `perf_log.semaphore`, so champ-select actions and icon downloads never queue behind match history; `close()` sets all three to None.
- `laneSemaphore(lane)` in `lol/connector.py` returns the lane's own attribute (None while the connector is closed or not started), so a connection set up without `start()`, as in the request tests, sets all three slots to one object, as `start()` does with the switch off.
- An icon download reads the whole body, writes `<path>.part` and renames it onto the path, so an icon file is never partial or empty; a non-200 answer or an empty body writes nothing and logs one warning line with the status, and the getter returns its path as for a downloaded icon (the widget shows a blank icon, the next call downloads again); the tests are `tests/test_connector_slots.py`.
- `connector.hasClientData` is True from the moment `start()` has loaded the client's own manager until the next `__reset`; while it is False, `connector.manager` is None or the manager that `lol/static_source.py` built from the Community Dragon mirror: `__reset` takes `static_source.manager` as it is then, and code that has awaited `static_source.ensureLoaded()` calls `connector.adoptStaticManager()`, which takes it only while no client data is loaded, so a connected client keeps its own manager.
- Without client data and while `connector.manager` is `static_source.manager`, the rune, profile, item, augment, summoner spell and champion icon getters make no client request and use no retry or semaphore: they return the local path when that file exists and is not empty, else download the icon from the Community Dragon mirror with `static_source.downloadIcon` (the same `.part` rule, one download per target path, at most 8 at a time) and return the path; a transport error or a timeout raises `StaticDataError`, the splash getter and a connector with any other manager or none raise the not-ready `ReferenceError` of a closed connector, and the tests are `tests/test_connector_offline_icons.py`.

### Testing Requirements
Behavior against the real client needs a logged-in LoL client (LCU), but the logic is unit-tested
without one. Run the suite from the repo root (`..` from here) with `QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -t .`
(`-t .` matters: it imports the modules as `tests.test_x`, so `tests/__init__.py` runs first and points the
config dir at a temp dir via `SERAPHINE_CONFIG_DIR`; without it the app is imported before that and the
run would read the real config, which `tests/test_config_dir.py` detects and fails on). Never launch the GUI to check a change: the offscreen unit tests and
`QT_QPA_PLATFORM=offscreen python main.py --version` / `--selftest` are the smoke tests.

### Common Patterns
- Qt + asyncio via `qasync`; long network calls are coroutines.
- Enums for typed config/icons/stylesheets (`Language`, `Icon`, `StyleSheet`).

## Dependencies

### Internal
- `lol/` ← used by `view/` and `components/` for data
- `common/` ← used everywhere for config, signals, styling

### External
- PySide6, PySide6-Fluent-Widgets, aiohttp, qasync, psutil

<!-- MANUAL: Any manually added notes below this line are preserved on regeneration -->
