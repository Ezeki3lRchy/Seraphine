"""Review prompts, not automatic feature approvals. Each prompt has a local check and a falsifiable test."""
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Idea:
    key: str
    pattern: str
    title: str
    area: str
    module: str
    marker: str
    benefit: str
    change: str
    test: str


RULES = (
    Idea('diagnostics', r'crash(?:pad|[ -]+dump)|minidump|native crash|崩溃转储',
         'Explain an abnormal exit on the next launch', 'Reliability', 'app/common/error_policy.py',
         'sys.excepthook',
         'A one-time notice at relaunch offers a private summary of the last unexpected exit.',
         'Check how native exits differ from handled Python exceptions and offer a local diagnostic summary.',
         'Force an exit in a disposable build, relaunch twice and check for one notice, no credentials and no upload.'),
    Idea('slow-start', r'slow game start|recording.{0,50}(?:seconds? to start|start delay|startup timeout)|录制启动超时',
         'Recover a late OBS start confirmation', 'Recording', 'app/lol/auto_recording.py', '_CONFIRM_TIMEOUT',
         'A slow OBS startup stays visible as pending until Seraphine can confirm the outcome.',
         'Reconcile a delayed start event with the current match and the last accepted request before declaring failure.',
         'Simulate a 25-second delay, a reconnect and a manual recording, then verify one start and no unowned stop.'),
    Idea('sharing', r'copy link|link sharing|public link|share (?:a )?clip|二维码|分享链接',
         'Make a shared clip easy to retrieve', 'Media', 'app/view/review_share.py', 'ShareDialog',
         'Copy or revoke a link for just the clip selected in the preview.',
         'Check the path from a saved range to a copyable link, its expiry and revocation.',
         'Share a short test range, verify the recipient cannot view the rest, revoke access and reopen the original.'),
    Idea('finish-recording', r'delet.{0,55}(?:new clip|process|recording)|storage limit|automatic cleanup|自动清理',
         'Keep unfinished media out of cleanup', 'Media', 'app/lol/recording_retention.py', 'RetentionLibrary',
         'Videos still being finalized stay off the list of files to remove.',
         'Check completion and recording ownership again before a size limit can select a video.',
         'Under a small limit, finish remuxing late and protect the current file, all saved ranges and all favorites.'),
    Idea('highlights', r'supercut|montage|automatic highlights|合成集锦|自动集锦',
         'Preview a reel of game events', 'Media', 'app/lol/recording_events.py', 'Marker',
         'Select game events and preview one reel without duplicate footage.',
         'Let players choose event types and preview merged, non-overlapping ranges before rendering.',
         'Merge two nearby kills, keep an unrelated assist separate and verify the resulting durations against the source.'),
    Idea('champ-select', r'hover.{0,32}(?:champion|build)|before lock.in|预选.{0,12}(?:英雄|出装)',
         'Preview builds before lock-in', 'Champion select', 'app/view/main_window.py', 'opggWindow',
         'See a build for a hovered champion without unexpectedly changing runes.',
         'Check whether a tentative pick can update the build preview without changing runes.',
         'Hover two champions rapidly and verify only the latest build remains and no loadout is applied.'),
    Idea('positions', r'position preference|lane preference|lobby position|首选位置|预选位置',
         'Remember preferred positions per queue', 'Lobby', 'app/lol/automation_controller.py', 'matchmaking',
         'Keep preferred positions for each queue and override them in the lobby.',
         'Compare position support with matchmaking and keep manual overrides for the rest of the lobby.',
         'Join a supported queue twice and change the secondary position by hand before queueing.'),
    Idea('bench', r'bench swap|bench champion|aram.{0,30}(?:swap|reroll)|大乱斗.{0,10}(?:交换|换英雄)',
         'Respect manual ARAM swaps', 'Champion select', 'app/lol/champ_select.py', 'benchSwap',
         'A manual choice cancels an automatic swap for the current lobby.',
         'Recheck the bench and manual changes when the preference timer finishes.',
         'Swap by hand during the countdown and verify the queued automatic action is discarded.'),
    Idea('history', r'match history filter|advanced filter|战绩筛选|战绩过滤',
         'Check filter semantics on incomplete matches', 'Career', 'app/lol/history_filter.py', 'HistoryFilter',
         'See how many matches could not be classified when history data is missing.',
         'Compare include and exclude groups across paged match sources, especially when a roster is incomplete.',
         'Search for ten results with one missing opposing roster and stop the second search midway.'),
    Idea('timeline', r'kill recap|damage breakdown|turret plate|击杀详情|伤害明细|防御塔镀层',
         'Explain why a kill lacks damage details', 'Match review', 'app/components/kill_recap.py', 'KillRecapDialog',
         'Distinguish unreported damage from zero damage in a kill recap.',
         'Check event ordering and keep unavailable damage distinct from zero.',
         'Open two kills at the same timestamp with only one damage list and verify the victim for each.'),
    Idea('privacy', r'streamer mode|stream privacy|hide summoner|直播模式|主播模式|隐私模式',
         'Review where identities remain visible', 'Client tools', 'app/common/config.py', 'streamPrivacy',
         'Know which windows can still reveal a player name when streaming.',
         'Compare the privacy toggle across names, account controls, hover text and secondary windows.',
         'Switch profiles with the mode enabled and inspect labels, tooltips and accessible names.'),
    Idea('assets', r'assets changed', 'Check game data after a patch', 'Game data', 'app/lol/static_source.py',
         'Champion names and icons stay paired after an asset update.',
         'communitydragon', 'Check for asset path and identifier changes before refreshing bundled data.',
         'Load one champion, one item and one localized label with the new version and verify their identifiers.'),
    Idea('client-api', r'(?:remove|rename|deprecat|break|change).{0,45}(?:endpoint|/lol-|/riotclient)|接口.{0,10}(?:下线|变更)',
         'Review changed client endpoints', 'Compatibility', 'app/lol/connector.py', '/lol-',
         'An unavailable client action is disabled with a clear explanation.',
         'Check which affected paths the connector uses and preserve safe handling of unavailable responses.',
         'Replay both the previous and new response shapes and verify unsupported actions do not send a write.'),
    Idea('obs-events', r'recordstatechanged|startrecord|stoprecord|outputpath|recording event',
         'Check OBS recording events', 'Recording', 'app/lol/obs_client.py', 'RecordStateChanged',
         'A recording stays attached to the correct game after an OBS reconnect.',
         'Compare recording state, output path and message order with the supported WebSocket protocol.',
         'Replay start, stop and reconnect out of order and verify the recording belongs to the correct match.'),
    Idea('window', r'window size|window scaling|high dpi|窗口大小|缩放',
         'Verify the client window repair', 'Windows', 'app/lol/tools.py', 'fixLCUWindow',
         'Repair a mis-sized League window without resizing a correct one.',
         'Compare DPI handling and detect incompatible client builds before attempting a resize.',
         'Check 100% and 150% scaling and confirm an already correct window stays unchanged.'),
)


HIDDEN = {'dropped', 'suggest dropping', 'deferred', 'paused', 'rejected', 'released', 'declined', 'done'}


def _backlog(root):
    path = root / 'docs/ideas/feature-backlog.md'
    if not path.is_file() or path.is_symlink():
        return {}
    status = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        cells = [s.strip() for s in line.strip('|').split('|')]
        if len(cells) >= 4 and (cells[0].isdecimal() or cells[0].startswith('REF-')):
            status[cells[0]] = cells[1]
            status[cells[2].casefold()] = cells[1]
    return status


def ideas(project, text, root: Path):
    """Surface verification tasks when there is local evidence. A marker never proves parity."""
    if not isinstance(text, str):
        raise TypeError('Invalid update text')
    if re.match(r'^(?:chore|style|ci|docs|build|test)(?:\(|:)', text, re.IGNORECASE):
        return
    backlog = _backlog(root)
    for rule in RULES:
        if not re.search(rule.pattern, text, re.IGNORECASE):
            continue
        section = ''
        if project == 'outplayed':
            line = next((line for line in text.splitlines() if re.search(rule.pattern, line, re.IGNORECASE)), '')
            heading, separator, _ = line.partition(' - ')
            if separator and re.fullmatch(r'[\w ,()-]{2,45}', heading):
                section = heading
        code = 'REF-' + rule.key
        decision = backlog.get(code, backlog.get(rule.title.casefold(), ''))
        if decision.casefold() in HIDDEN:
            continue
        module = root / rule.module
        if module.is_file() and not module.is_symlink():
            found = rule.marker.casefold() in module.read_text(encoding='utf-8').casefold()
            local = 'Related code found' if found else 'Marker absent, inspect manually'
        else:
            local = 'Module unavailable, inspect manually'
        yield {'id': code, 'title': rule.title, 'area': rule.area, 'module': rule.module,
               'marker': rule.marker, 'local': local, 'benefit': rule.benefit, 'change': rule.change, 'test': rule.test,
               'section': section, 'decision': decision or 'candidate'}


def open_topics(root, candidates):
    """Respect later decisions even if this run brought no new upstream changes."""
    backlog = _backlog(root)
    active = {}
    for key, item in candidates.items():
        status = backlog.get(key, backlog.get(item['title'].casefold(), item['decision']))
        if status.casefold() not in HIDDEN:
            active[key] = {**item, 'decision': status}
    return active
