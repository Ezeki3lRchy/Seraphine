from PySide6.QtCore import QObject, Signal


class SignalBus(QObject):
    # listener:
    tasklistNotFound = Signal()

    lolClientStarted = Signal(int)
    lolClientEnded = Signal()
    lolClientChanged = Signal(int)
    # first listener pass found no client: "not in a game" is known (update download)
    lolClientAbsent = Signal()

    terminateListeners = Signal()

    # connector:
    lcuApiExceptionRaised = Signal(str, BaseException)
    currentSummonerProfileChanged = Signal(dict)
    clientPlatformReady = Signal()
    initialGameStatus = Signal(object)  # None means the first phase could not be confirmed
    gameStatusChanged = Signal(str)
    champSelectChanged = Signal(dict)
    lobbyChanged = Signal(dict)
    getCmdlineError = Signal()

    # career_interface
    careerGameBarClicked = Signal(str)

    # game_info_interface: (puuid, name, gameId)
    gameInfoBarClicked = Signal(str, str, str)

    # jumps:
    toCareerInterface = Signal(str)

    # saved players (app/lol/saved_players.py): a player was saved / removed or their
    # cached name, icon or rank changed
    savedPlayersChanged = Signal()
    # Editing a note must not rebuild the list that owns the editor.
    savedPlayerNoteChanged = Signal()

    # own accounts (app/lol/accounts.py): the cached name, icon or rank of one changed
    accountsChanged = Signal()

    # style:
    customColorChanged = Signal(str)

    # manual update check: setting_interface -> main_window, and back when done
    checkUpdateRequested = Signal()
    checkUpdateFinished = Signal()
    # update download progress (dict from update_progress.progressPayload), throttled
    # by the sender: MainWindow (background download) and UpdateMessageBox (dialog)
    updateProgressChanged = Signal(object)
    # the settings card's "Restart to update": setting_interface -> main_window
    restartToUpdateRequested = Signal()

    # OBS: the password is only passed at connect time, never stored in cfg.
    obsSettingsChanged = Signal(str)
    obsDirectoryChanged = Signal()  # refresh the library without restarting the OBS connection
    obsStatusChanged = Signal(str, str)  # state, optional recording filename
    recordingLinksChanged = Signal(object)  # Match whose playable files changed
    recordingRetentionRequested = Signal(object)  # verified automatic stop, folder and cancellation guard
    recordingOwnerChanged = Signal(object)  # current profile or None after client shutdown
    reviewRequested = Signal(object)  # verified Match selected from Career
    recordingContext = Signal(str, object)  # gameflow phase (empty on disconnect), resolved session if available

    # OPGG:
    toOpggBuildInterface = Signal(int, str, str)

    # live_client: item gold summary of the running game (dict), None when there is none
    liveGameDataChanged = Signal(object)
    # Local participation and perf_counter request start, independent of scoreboard changes.
    livePlayerSampled = Signal(bool, float)
    # The match panel resolves each champion once and shares its pixmap with the overlay.
    liveChampionIconLoaded = Signal(str, object)


signalBus = SignalBus()
