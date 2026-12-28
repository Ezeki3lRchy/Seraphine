"""Print the previous Windows release of this repo (read-only, through gh).

Usage: python tools/prev_release.py [--version X.Y.Z] [--repo OWNER/NAME] [--all-self-updating]

Prints the highest vX.Y.Z release below VERSION (app/common/config.py, or
--version) that has a Seraphine.7z asset, as X.Y.Z on one line. With
--all-self-updating, prints every such release from 1.4.6 on (the first version
that can update itself), lowest first, one per line. Drafts, prereleases and tags
that are not vX.Y.Z are ignored. Prints nothing to stdout and exits 1 when there
is no such release, VERSION / --version is not X.Y.Z, or gh fails; a usage error
(unknown option) exits 2 (argparse).

Reads the paginated GitHub Releases API through one `gh api` process. Never imports
the app (app/common/release_names.py and tools/read_version.py are loaded by path).
"""
import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = 'Ezeki3lRchy/Seraphine'
FIRST_SELF_UPDATING = (1, 4, 6)
TAG_RE = re.compile(r'v(\d+)\.(\d+)\.(\d+)', re.ASCII)
REPO_RE = re.compile(r'[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+')


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


release_names = _load('release_names', os.path.join(ROOT, 'app', 'common', 'release_names.py'))


class GhError(Exception):
    pass


def _gh(args):
    """stdout of `gh <args>`; GhError on a missing gh or a non-zero exit."""
    try:
        r = subprocess.run(['gh'] + args, capture_output=True, text=True,
                           encoding='utf-8', timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GhError('gh %s: %s' % (args[0], type(e).__name__)) from None
    if r.returncode != 0:
        # Only fixed hints are safe to forward to a public build log.
        error = (r.stderr or '').lower()
        hint = ''
        if 'unknown flag' in error and '--slurp' in error:
            hint = ', upgrade gh to a version supporting --slurp'
        elif 'rate limit' in error:
            hint = ', GitHub API rate limit reached'
        elif 'http 401' in error or 'gh auth login' in error or 'bad credentials' in error:
            hint = ', check GitHub authentication'
        raise GhError('gh %s failed (exit %d%s)' % (args[0], r.returncode, hint))
    return r.stdout


def parseVersion(text):
    m = re.fullmatch(r'(\d+)\.(\d+)\.(\d+)', text or '', re.ASCII)
    return tuple(int(x) for x in m.groups()) if m else None


def windowsReleases(pages, below):
    """Validate all pages before returning sorted version tuples with full Windows packages."""
    if not isinstance(pages, list) or not pages:
        raise ValueError('missing release pages')
    out = set()
    for page in pages:
        if not isinstance(page, list):
            raise ValueError('invalid release page')
        for release in page:
            tag, draft, prerelease, assets = (release[k] for k in
                                              ('tag_name', 'draft', 'prerelease', 'assets'))
            if not isinstance(tag, str) or type(draft) is not bool or type(prerelease) is not bool:
                raise ValueError('invalid release')
            if not isinstance(assets, list):
                raise ValueError('invalid assets')
            names = [asset['name'] for asset in assets]
            if any(not isinstance(name, str) for name in names):
                raise ValueError('invalid asset name')
            match = TAG_RE.fullmatch(tag)
            if match and not draft and not prerelease and release_names.FULL_WIN in names:
                version = tuple(int(x) for x in match.groups())
                if version < below:
                    out.add(version)
    return sorted(out)


def main(argv=None, gh=_gh):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--version', help='X.Y.Z to look below (default: VERSION in app/common/config.py)')
    p.add_argument('--repo', default=REPO)
    p.add_argument('--all-self-updating', action='store_true')
    a = p.parse_args(argv)
    if not REPO_RE.fullmatch(a.repo) or a.repo.split('/')[1] in ('.', '..'):
        p.error('--repo must be OWNER/NAME')

    version = a.version
    if version is None:
        reader = _load('read_version', os.path.join(HERE, 'read_version.py'))
        try:
            version = reader.read_version()
        except OSError as e:
            version = None
            print('prev_release: cannot read VERSION: %s' % type(e).__name__, file=sys.stderr)
    below = parseVersion(version)
    if below is None:
        print('prev_release: not an X.Y.Z version: %r' % (version,), file=sys.stderr)
        return 1

    try:
        pages = json.loads(gh(['api', '--method', 'GET', '--paginate', '--slurp',
                               'repos/%s/releases?per_page=100' % a.repo]))
        versions = windowsReleases(pages, below)
        if a.all_self_updating:
            found = [v for v in versions if v >= FIRST_SELF_UPDATING]
        else:
            found = versions[-1:]
    except GhError as e:
        print('prev_release: %s' % e, file=sys.stderr)
        return 1
    except (ValueError, TypeError, AttributeError, KeyError) as e:
        print('prev_release: unexpected gh output (%s)' % type(e).__name__, file=sys.stderr)
        return 1

    if not found:
        print('prev_release: no release below %s with %s in %s'
              % (version, release_names.FULL_WIN, a.repo), file=sys.stderr)
        return 1
    for v in found:
        print('%d.%d.%d' % v)
    return 0


if __name__ == '__main__':
    sys.exit(main())
