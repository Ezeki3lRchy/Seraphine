"""Compare the README watch list to reviewed releases and revisions. Python 3.10+, standard library."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

if __package__:
    from .reference_ideas import ideas, open_topics
else:
    from reference_ideas import ideas, open_topics


HERE = Path(__file__).resolve().parents[1]
FOLDER = Path('docs/ideas/reference-updates')
AKARI = 'LeagueAkari/LeagueAkari'
OUTPLAYED = 'https://support.overwolf.com/support/solutions/articles/9000304979-outplayed-release-notes'
DRAGON = 'https://raw.communitydragon.org/latest/content-metadata.json'
GITHUB = 'https://api.github.com/repos/'
START, END = '<!-- reference-probe:start -->', '<!-- reference-probe:end -->'
SHA = re.compile('[a-f0-9]{40}')
LIMIT = 8 * 1024 * 1024


@dataclass(frozen=True)
class Source:
    name: str
    key: str
    url: str


def sources(markdown):
    """Only first-column project links in the delimited table are network inputs."""
    if markdown.count(START) != 1 or markdown.count(END) != 1 or markdown.index(START) >= markdown.index(END):
        raise ValueError('Missing or ambiguous reference table')
    table = markdown.split(START)[1].split(END)[0]
    rows = []
    for line in table.splitlines():
        if not line.lstrip().startswith('| ['):
            continue
        link = re.match(r'^\s*\| \[([^]\n|]+)\]\(([^)]+)\)\s*\|', line)
        if not link:
            raise ValueError('Invalid reference row')
        name, url = link.groups()
        project = re.fullmatch(r'https://github\.com/([\w.-]+/[\w.-]+)/?', url, flags=re.ASCII)
        if project and all(p.strip('.') for p in project[1].split('/')):
            key = project[1]
        elif url == 'https://www.overwolf.com/app/overwolf-outplayed':
            key = 'outplayed'
        elif url == 'https://www.communitydragon.org/docs/assets':
            key = 'communitydragon'
        else:
            raise ValueError('Add a parser for this project before including it in the watch list')
        if any(s.key.lower() == key.lower() for s in rows):
            raise ValueError('Duplicate project in reference table')
        rows.append(Source(name, key, url))
    if not rows:
        raise ValueError('Empty reference table')
    return rows


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def clean(value, limit=115):
    """Keep externally supplied titles to a short, inert label. Never render remote HTML."""
    s = ' '.join(str(value).split()).replace('https://', '').replace('http://', '')
    s = re.sub(r'[^\w .,，:：!?。+/@()·—–-]', '', s).strip()
    return s if len(s) <= limit else s[:limit - 1].rstrip() + '…'


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Reader:
    def __init__(self):
        self.opener = build_opener(NoRedirect)
        self.limited = False

    def __call__(self, url):
        github = url.startswith(GITHUB)
        if not github and url not in (OUTPLAYED, DRAGON):
            raise ValueError('Unexpected feed')
        if github and self.limited:
            raise ValueError('GitHub quota exhausted')
        request = Request(url, headers={'User-Agent': 'Seraphine-Reference-Probe/1.0',
                                       'Accept': 'application/vnd.github+json' if github else '*/*'})
        try:
            with self.opener.open(request, timeout=18) as reply:
                if github and reply.headers.get('X-RateLimit-Remaining') == '0':
                    self.limited = True
                declared = reply.headers.get('Content-Length')
                body = reply.read(LIMIT + 1)
                if declared and len(body) != int(declared):
                    raise ValueError('Incomplete network response')
        except HTTPError as error:
            error.close()  # No response body is needed for status and quota handling.
            if github and error.code in (403, 429):
                self.limited = True
            if github and error.code == 404 and url.endswith('/releases/latest'):
                # The preceding commits request must already have established that the repo exists.
                return None
            raise
        if len(body) > LIMIT:
            raise ValueError('Response exceeds the read limit')
        return body.decode('utf-8') if url == OUTPLAYED else json.loads(body)


class Notes(HTMLParser):
    """Read version headings, labels and bullet text, ignoring navigation and scripts."""
    def __init__(self):
        super().__init__()
        self.sections = {}
        self.version = self.tag = None
        self.blocked = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style', 'nav', 'footer', 'noscript'):
            self.blocked += 1
        if not self.blocked and tag in ('h1', 'h2', 'h3', 'li', 'p'):
            self.tag, self.parts = tag, []

    def handle_data(self, data):
        if not self.blocked and self.tag:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'nav', 'footer', 'noscript'):
            self.blocked = max(0, self.blocked - 1)
        if self.blocked or self.tag != tag:
            return
        value = ' '.join(' '.join(self.parts).split())
        self.tag = None
        if tag in ('h1', 'h2'):
            match = re.fullmatch(r'(?:Current\s*:\s*)?Version\s+(\d+(?:\.\d+){0,3})', value, re.IGNORECASE)
            self.version = match[1] if match else None
            if self.version:
                if self.version in self.sections:
                    raise ValueError('Ambiguous release heading')
                self.sections[self.version] = []
        elif self.version and value:
            self.sections[self.version].append(value)


def release_signal(version, url, text):
    return {'label': clean(version), 'url': url, 'text': text}


def outplayed(previous, fetch, review_current=False):
    notes = Notes()
    notes.feed(fetch(OUTPLAYED))
    notes.close()
    if not notes.sections:
        raise ValueError('No release headings')
    version = next(iter(notes.sections))
    if len(notes.sections[version]) < 2:
        raise ValueError('Incomplete release')
    snap = {'version': version, 'notes': digest(notes.sections[version])}
    signals = []
    old = previous.get('version')
    for tag, lines in notes.sections.items():
        if tag == old and (tag != version or previous.get('notes', snap['notes']) == snap['notes']):
            break
        signals.append(release_signal('v' + tag, OUTPLAYED, '\n'.join(lines)))
        if not old or old == version:
            break
    if review_current and not signals:
        signals.append(release_signal('v' + version, OUTPLAYED, '\n'.join(notes.sections[version])))
    notice = 'Previous release is outside the visible notes. Check intervening releases.' if (
        old and old not in notes.sections) else ''
    return snap, signals, OUTPLAYED, notice


def github(source, previous, fetch, review_current=False):
    api = GITHUB + source.key
    commit = fetch(api + '/commits?per_page=1')[0]
    head = commit['sha']
    if not isinstance(head, str) or not SHA.fullmatch(head):
        raise ValueError('Invalid revision')
    release = fetch(api + '/releases/latest')
    tag = release['tag_name'] if release else ''
    if release and (release.get('prerelease') or release.get('draft') or not tag):
        raise ValueError('Invalid stable release')
    if not release and previous.get('version'):
        raise ValueError('Previously visible release unavailable')
    body = (release.get('body') or '') if release else ''
    snap = {'head': head, 'version': tag, 'notes': digest(body)}
    signals, notice = [], ''
    changed_release = (not previous or tag != previous.get('version', tag)
                       or previous.get('notes', snap['notes']) != snap['notes'])
    if release and (review_current or changed_release):
        signals.append(release_signal('Release ' + tag, source.url + '/releases/tag/' + quote(tag, safe=''), body))
    old = previous.get('head')
    link = source.url + '/commit/' + head
    if old and old != head:
        if not SHA.fullmatch(old):
            raise ValueError('Invalid reviewed revision')
        pair = old + '...' + head
        link = source.url + '/compare/' + pair
        comparison = fetch(api + '/compare/' + pair + '?per_page=100')
        if comparison['status'] != 'ahead':
            raise ValueError('History diverged, check the branch before changing the baseline')
        commits = list(comparison['commits'])
        count = comparison['total_commits']
        if not commits:
            raise ValueError('Empty comparison')
        # Bound work per source. Use immutable SHAs for every page of a comparison.
        page = 1
        while len(commits) == 100 * page and len(commits) < count and page < 5:
            page += 1
            more = fetch(api + '/compare/' + pair + '?per_page=100&page=' + str(page))
            if more.get('total_commits') != count or more.get('status') != 'ahead':
                break
            commits.extend(more['commits'])
        if len(commits) != count or len({c['sha'] for c in commits}) != count or commits[-1]['sha'] != head:
            notice = 'Incomplete comparison. The reviewed revision has been kept.'
        for entry in commits:
            sha = entry['sha']
            if not SHA.fullmatch(sha):
                raise ValueError('Invalid change')
            message = entry['commit']['message'].strip()
            title = clean(message.partition('\n')[0], 88)
            signals.append(release_signal(sha[:8] + ' ' + title, source.url + '/commit/' + sha, message))
    return snap, signals, link, notice


def observe(source, previous, fetch, review_current=False):
    if source.key == 'outplayed':
        return outplayed(previous, fetch, review_current)
    if source.key == 'communitydragon':
        version = fetch(DRAGON)['version']
        if not re.fullmatch(r'\d+\.\d+\.[\w.+-]+', version, re.ASCII):
            raise ValueError('Invalid asset version')
        changes = [] if not previous or previous.get('version') == version else [
            release_signal(version, DRAGON, 'assets changed')]
        return {'version': version}, changes, DRAGON, ''
    return github(source, previous, fetch, review_current)


def version_text(snapshot):
    tag, head = snapshot.get('version'), snapshot.get('head')
    if not head:
        return clean(tag or '—')
    return (clean(tag) if tag else 'no release') + ' · ' + head[:8]


def checked_baseline(root, catalog):
    source_file = root / FOLDER / 'reviewed.json'
    reviewed = json.loads(source_file.read_text(encoding='utf-8')) if source_file.exists() else {}
    if not isinstance(reviewed, dict) or any(not isinstance(v, dict) for v in reviewed.values()):
        raise ValueError('Invalid baseline')
    # Import the previous private check once, without modifying the other reviewer's pointer.
    log = root / 'docs/ideas/league-akari-comparison.md'
    if AKARI in catalog and AKARI not in reviewed and log.is_file() and not log.is_symlink():
        matches = re.findall(r'^Last checked commit:\s*([a-f0-9]{40})\s*$', log.read_text(encoding='utf-8'), re.MULTILINE)
        if len(matches) != 1:
            raise ValueError('The local Akari comparison has no unique review pointer')
        reviewed[AKARI] = {'head': matches[0]}
    return reviewed


def inspect(root, fetch, review_current=()):
    projects = sources((root / 'readme.md').read_text(encoding='utf-8'))
    zh = root / 'readme.zh-CN.md'
    if zh.is_file() and [s.key for s in projects] != [s.key for s in sources(zh.read_text(encoding='utf-8'))]:
        raise ValueError('English and Chinese reference tables differ')
    catalog = {s.key for s in projects}
    if set(review_current) - (catalog - {'communitydragon'}):
        raise ValueError('Choose a listed GitHub owner/repo or outplayed to review current release notes')
    reviewed = checked_baseline(root, catalog)
    rows, observed, topics = [], {}, {}
    for project in projects:
        previous = reviewed.get(project.key, {})
        row = {'name': project.name, 'key': project.key, 'before': version_text(previous), 'url': project.url}
        rows.append(row)
        try:
            include_release = project.key in review_current
            current, signals, url, warning = observe(project, previous, fetch, include_release)
            changed = any(v != current.get(k) for k, v in previous.items())
            status = 'First observation' if not previous else 'Changed' if changed else 'Unchanged'
            row.update(after=version_text(current), url=url, warning=warning, status=status, evidence=[])
            if not warning:
                observed[project.key] = current
            else:
                row['status'] = 'Incomplete'
            source_topics = []
            for signal in signals:
                evidence = {'source': project.name, 'label': signal['label'], 'url': signal['url']}
                if include_release and '/commit/' not in signal['url']:
                    # A release check can surface an existing feature even without a new version.
                    evidence['label'] += ' (release review)'
                row['evidence'].append(evidence)
                if (changed or include_release) and not warning:
                    for idea in ideas(project.key, signal['text'], root):
                        item = evidence
                        if project.key == 'outplayed' and idea.get('section'):
                            item = {**evidence, 'label': evidence['label'] + ' · ' + idea['section']}
                        source_topics.append((idea, item))
            for idea, evidence in source_topics:
                topic = topics.setdefault(idea['id'], {**idea, 'evidence': []})
                if evidence not in topic['evidence']:
                    topic['evidence'].append(evidence)
        except (OSError, HTTPException, ValueError, TypeError, IndexError, KeyError, AttributeError) as exc:
            observed.pop(project.key, None)
            detail = ('HTTP ' + str(exc.code)) if isinstance(exc, HTTPError) else (
                str(exc) if type(exc) is ValueError else type(exc).__name__)
            row.update(after='—', status='Check failed', warning=clean(detail), evidence=[])
    return {'base': digest(reviewed), 'observed': observed, 'rows': rows, 'topics': list(topics.values()),
            'release_reviews': sorted(set(review_current))}


def write(path, content):
    """Replace one generated file atomically, leaving other notes alone."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError('Refusing a linked output')
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(content.encode('utf-8'))
    name = Path(temp.name)
    try:
        name.replace(path)
    finally:
        name.unlink(missing_ok=True)


def save(path, data):
    write(path, json.dumps(data, sort_keys=True, ensure_ascii=False, indent=2) + '\n')


def evidence_link(evidence):
    return f"[{clean(evidence['source'])} · {clean(evidence['label'])}]({evidence['url']})"


def report(result, scan_id, when):
    lines = ['# Reference check', '', f'{when} · {scan_id}', '',
             'Release tags and default-branch commits are independent signals.',
             'A first observation establishes a reference point and does not establish when a feature shipped.', '',
             '| Project | Reviewed | Observed | Result |', '|---|---|---|---|']
    if result.get('release_reviews'):
        lines.insert(6, 'Extra release reviews can suggest previously available features without a version change.')
    for row in result['rows']:
        lines.append(f"| [{clean(row['name'])}]({row['url']}) | {row['before']} | {row['after']} | {row['status']} |")
    for row in result['rows']:
        if row['warning'] or row['evidence']:
            lines += ['', '## ' + clean(row['name']), '']
            if row['warning']:
                lines.append('**Review required.** ' + clean(row['warning']))
            for entry in row['evidence'][:16]:
                lines.append('- ' + evidence_link(entry))
            if len(row['evidence']) > 16:
                lines.append(f"- [View all {len(row['evidence'])} signals]({row['url']})")
    lines += ['', '## Suggested checks', '']
    if not result['topics']:
        lines.append('No matching proposal rules fired.')
    for idea in result['topics']:
        lines.append('- ' + idea['id'] + ' · ' + idea['title'])
    lines += ['', 'Review the [local roadmap](roadmap.md) and [technical checks](technical-review.md).',
              'Acknowledge this comparison after reviewing its evidence.',
              '', '    python3 tools/reference_probe.py accept ' + scan_id, '']
    return '\n'.join(lines)


def board(candidates):
    rows = ['# Candidate features', '',
            'Review these against local usage, existing releases and the upstream license before prioritizing them.',
            'Check actual behavior before marking a gap.', '',
            '| # | Status | Feature | What the user sees | Source | Size | Area |', '|---|---|---|---|---|---|---|']
    tech = ['# Upgrade checks', '',
            'Markers locate related code and require a behavior check before a decision.',
            'Inspect the linked change and the affected platform before updating the backlog.', '']
    for key, topic in sorted(candidates.items()):
        links = ' · '.join(evidence_link(e) for e in topic['evidence'][:3])
        sources = ['- ' + evidence_link(e) for e in topic['evidence']]
        title = topic['title']
        rows.append(f"| {key} | {clean(topic['decision'])} | [{title}](technical-review.md#{key.lower()}) "
                    f"| {topic['benefit']} | {links} | TBD | {topic['area']} |")
        tech += ['## ' + key, '', '**' + title + '**', '', *sources, '',
                 f"Local check in \x60{topic['module']}\x60 for \x60{topic['marker']}\x60 — {topic['local']}.",
                 topic['change'], '', '**Acceptance**', '', topic['test'], '']
    if not candidates:
        rows.append('\nNo open candidates.')
        tech.append('No open candidates.')
    return '\n'.join(rows) + '\n', '\n'.join(tech) + '\n'


def private_dir(root):
    path = root / FOLDER
    if root != root.resolve() or path.resolve() != path:
        raise ValueError('Refusing linked document directories')
    return path


def check(root, fetch, review_current=()):
    folder = private_dir(root)
    result = inspect(root, fetch, review_current)
    scan_id = digest(result)[:16]
    when = datetime.now(timezone.utc).replace(microsecond=0).isoformat()  # noqa: UP017 - supports Python 3.10
    content = report(result, scan_id, when)
    archive = folder / 'history' / (scan_id + '.md')
    if archive.parent.is_symlink():
        raise ValueError('Refusing a linked history directory')
    if not archive.exists():
        write(archive, content.replace('](roadmap.md)', '](../roadmap.md)')
              .replace('](technical-review.md)', '](../technical-review.md)'))
    path = folder / 'candidates.json'
    candidates = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    for proposal in result['topics']:
        key = proposal['id']
        older = candidates.get(key, {}).get('evidence', [])
        evidence = proposal['evidence'] + [entry for entry in older if entry not in proposal['evidence']]
        candidates[key] = {**proposal, 'evidence': evidence}
    roadmap, technical = board(open_topics(root, candidates))
    save(path, candidates)
    write(folder / 'roadmap.md', roadmap)
    write(folder / 'technical-review.md', technical)
    write(folder / 'latest.md', content)
    save(folder / 'pending.json', result)
    print(f"{folder / 'latest.md'}  [{scan_id}]")
    for row in result['rows']:
        print(f"{row['name']}   {row['status']}   {row['after']}   {row['warning']}".rstrip())
    for topic in result['topics']:
        print(topic['id'], topic['title'])
    return 1 if any(row['warning'] or row['status'] == 'Check failed' for row in result['rows']) else 0


def accept(root, scan_id):
    folder = private_dir(root)
    pending = json.loads((folder / 'pending.json').read_text(encoding='utf-8'))
    if digest(pending)[:16] != scan_id:
        raise ValueError('The pending check has changed')
    reviewed = checked_baseline(root, {row['key'] for row in pending['rows']})
    if pending['base'] != digest(reviewed):
        raise ValueError('The reviewed baseline has changed')
    if not pending['observed']:
        raise ValueError('No successful checks to accept')
    reviewed.update(pending['observed'])
    save(folder / 'reviewed.json', reviewed)
    print('Acknowledged successful sources. No feature decisions changed.')


def private_note(root, path):
    if path.resolve() != path:
        raise ValueError('Refusing a linked note')
    relative = path.relative_to(root).as_posix()
    result = subprocess.run(['git', 'check-ignore', '--quiet', '--', relative], cwd=root, capture_output=True, check=False)
    if result.returncode:
        raise ValueError('Only ignored, untracked local notes can be edited')
    return path.read_bytes()


def add_to_backlog(root, key):
    """Add one explicitly selected proposal to the existing private table. Preserve other rows byte for byte."""
    folder = private_dir(root)
    path = root / 'docs/ideas/feature-backlog.md'
    original = private_note(root, path)
    lines = original.decode('utf-8').splitlines(keepends=True)
    candidates = json.loads((folder / 'candidates.json').read_text(encoding='utf-8'))
    topic = open_topics(root, candidates).get(key)
    if not topic or not re.fullmatch(r'REF-[a-z-]+', key):
        raise ValueError('Choose an open candidate from roadmap.md')
    header = ['#', 'status', 'feature', 'what the user sees', 'source', 'size', 'area']
    tables = []
    for n, line in enumerate(lines):
        if not line.lstrip().startswith('|'):
            continue
        cells = [value.strip().casefold() for value in line.strip().strip('|').split('|')]
        if cells == header:
            tables.append(n)
        if len(cells) >= 3 and (cells[0] == key.casefold() or cells[2] == topic['title'].casefold()):
            print('Already in the local backlog.')
            return
    if len(tables) != 1:
        raise ValueError('Expected one seven-column feature table in the local backlog')
    index = tables[0] + 1
    if index >= len(lines) or not re.fullmatch(r'\|(?:\s*:?-+:?\s*\|){7}', lines[index].strip()):
        raise ValueError('The local backlog has an invalid table separator')
    while index < len(lines) and lines[index].lstrip().startswith('|'):
        index += 1
    ending = '\r\n' if lines[tables[0]].endswith('\r\n') else '\n'
    prefix = '' if lines[index - 1].endswith('\n') else ending
    # Save evidence and acceptance criteria even if a later decision closes this candidate.
    details = folder / 'proposals' / (key + '.md')
    if details.resolve() != details:
        raise ValueError('Refusing a linked proposal')
    if not details.exists():
        write(details, board({key: topic})[1])
    row = (f"| {key} | candidate | {topic['title']} | {topic['benefit']} | "
           f"[Evidence and test](reference-updates/proposals/{key}.md) | TBD | {topic['area']} |")
    lines.insert(index, prefix + row + ending)
    if private_note(root, path) != original:
        raise ValueError('The backlog changed during the review')
    write(path, ''.join(lines))
    print('Added one candidate to the private backlog.')


def link_docs(root):
    """Optional one-time local links. Never create a shadow copy of a missing personal note."""
    folder = private_dir(root)
    if not (folder / 'latest.md').is_file():
        raise ValueError('Run the check first')
    paths = [root / 'docs/ideas' / name for name in (
        'feature-backlog.md', 'league-akari-comparison.md', 'outplayed-comparison.md')]
    paths.extend(sorted((root / 'docs').glob('update-advice-*.md'))[-1:])
    marker = '<!-- local-reference-check -->'
    changes = []
    for path in paths:
        if not path.is_file():
            continue
        original = private_note(root, path)
        if marker.encode() in original:
            continue
        links = [f"[{label}]({Path(os.path.relpath(folder / file, path.parent)).as_posix()})" for label, file in (
            ('Latest comparison', 'latest.md'), ('Candidate features', 'roadmap.md'),
            ('Technical checks', 'technical-review.md'))]
        section = '\n\n' + marker + '\n## Reference updates\n\n' + ' · '.join(links) + '\n'
        changes.append((path, original, section))
    for path, original, section in changes:
        if path.read_bytes() != original:
            raise ValueError('A local note changed during the check')
        write(path, original.decode('utf-8') + section)
    print(f'Linked {len(changes)} private notes.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command')
    scan = sub.add_parser('check', help='Compare public references and write local review notes')
    scan.add_argument('--review-current', action='append', default=[], metavar='PROJECT',
                      help='Also evaluate the current release of outplayed or an owner/repo, even when unchanged')
    sub.add_parser('accept', help='Advance successful baselines after review').add_argument('scan_id')
    sub.add_parser('add-to-backlog', help='Append one candidate to an ignored local feature table').add_argument('id')
    sub.add_parser('link-docs', help='Link the reports from existing ignored roadmap and upgrade notes')
    args = parser.parse_args()
    try:
        if args.command == 'accept':
            accept(HERE, args.scan_id)
        elif args.command == 'add-to-backlog':
            add_to_backlog(HERE, args.id)
        elif args.command == 'link-docs':
            link_docs(HERE)
        else:
            return check(HERE, Reader(), getattr(args, 'review_current', ()))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f'Reference check failed: {exc}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
