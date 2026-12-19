"""Read-only diff of a server-configured checkout. No client path parameters."""

import hashlib
import os
from pathlib import Path
import subprocess
import threading
import time


_SECONDS = 8
_FILES = 200
_LIST_BYTES = 256 * 1024
_PATCH_BYTES = 64 * 1024
_TOTAL_BYTES = 512 * 1024
# Expanding hidden lines asks for one file with full context; whole files are bigger than hunks.
_FILE_BYTES = 4 * 1024 * 1024


class _Deadline(Exception):
    pass


def _git_env():
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
    env.update(GIT_OPTIONAL_LOCKS='0', GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0', LC_ALL='C')
    return env


def _run(root, *args, codes=(0,)):
    """A small read-only git query in `root`; returns stripped stdout text, or None on failure."""
    try:
        done = subprocess.run(['git', '--no-pager', '-c', 'core.fsmonitor=false', *args], cwd=root, env=_git_env(),
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.decode('utf8', 'replace').strip() if done.returncode in codes else None


def _slug(name):
    return ''.join(c if c.isalnum() or c in '._-' else '~' for c in name)[:100]


def targets(repo):
    """What can be reviewed in this repository, for the diff page's sidebar.

    - one "uncommitted" entry per worktree: its changes against its own HEAD;
    - one "branch" entry per local branch: everything since it left the base branch, including the
      uncommitted changes of the worktree it is checked out in, if any.
    Each has a stable id; the server only ever diffs a target it listed here.
    """
    root = Path(repo).resolve(strict=True)
    listing = _run(root, 'worktree', 'list', '--porcelain') or ''
    worktrees = []
    for block in listing.split('\n\n'):
        fields = dict(line.split(' ', 1) if ' ' in line else (line, '') for line in block.splitlines())
        if 'worktree' not in fields or 'bare' in fields:
            continue
        path = Path(fields['worktree']).resolve()
        branch = fields.get('branch', '').removeprefix('refs/heads/') or None
        status = _run(path, 'status', '--porcelain=v1', '--untracked-files=normal')
        worktrees.append({'path': path, 'name': path.name, 'branch': branch,
                          'changes': None if status is None else len(status.splitlines())})
    # The base is the remote's main branch, as on GitHub: a branch's diff is what its pull request would
    # show, and local main shows the commits not pushed yet. It is the remote as of the last fetch (this
    # never fetches). Without a remote, the local main branch.
    base = None
    head = _run(root, 'symbolic-ref', '-q', '--short', 'refs/remotes/origin/HEAD', codes=(0, 1))
    for candidate in ([head] if head else []) + ['origin/main', 'origin/master', 'main', 'master']:
        if _run(root, 'rev-parse', '--verify', '-q', candidate + '^{commit}', codes=(0, 1)):
            base = candidate
            break
    names = (_run(root, 'for-each-ref', '--format=%(refname:short)', 'refs/heads') or '').splitlines()
    checked_out = {w['branch']: w['path'] for w in worktrees if w['branch']}
    result = {'base': base, 'targets': []}
    for w in worktrees:
        own = w['path'] == root
        result['targets'].append({'id': 'local' if own else 'wt.' + _slug(w['name']), 'kind': 'uncommitted',
                                  'name': w['name'], 'branch': w['branch'], 'changes': w['changes'],
                                  'path': str(w['path']), 'current': own})
    for name in names:
        ahead = _run(root, 'rev-list', '--count', f'{base}..{name}') if base else None
        result['targets'].append({'id': 'br.' + _slug(name), 'kind': 'branch', 'name': name, 'base': base,
                                  'commits': int(ahead) if ahead and ahead.isdigit() else None,
                                  'path': str(checked_out[name]) if name in checked_out else None})
    return result


_FIELD, _RECORD = '\x01', '\x02'  # not whitespace, so _run's strip() keeps empty fields


def _commits(root, base, tip, limit=250):
    """The branch's commits since `base`, oldest first, for the Commits tab and a default description."""
    out = _run(root, 'log', '--reverse', f'--max-count={limit}', '--no-color',
               '--format=%H%x01%an%x01%aI%x01%s%x01%b%x02', f'{base}..{tip}')
    commits = []
    for record in (out or '').split(_RECORD):
        fields = record.strip('\n').split(_FIELD)
        if len(fields) == 5:
            sha, author, date, subject, body = fields
            commits.append({'sha': sha, 'author': author, 'date': date, 'subject': subject, 'body': body.strip()})
    return commits


def snapshot_target(repo, target_id, full_context=False, only=None):
    """Snapshot one target from targets(); unknown ids are refused."""
    listed = targets(repo)
    target = next((t for t in listed['targets'] if t['id'] == target_id), None)
    if target is None:
        raise LookupError('Unknown diff target')
    if target['kind'] == 'uncommitted':
        result = snapshot(target['path'], full_context, only=only)
    else:
        base = listed['base']
        if not base:
            raise ValueError('No base branch (main or master) to compare against')
        root = Path(repo).resolve(strict=True)
        merge_base = _run(root, 'merge-base', base, target['name'])
        if not merge_base:
            raise ValueError('The branch has no common history with ' + base)
        if target['path']:
            # Checked out: the worktree's files, including uncommitted changes, against the fork point.
            result = snapshot(target['path'], full_context, base=merge_base, only=only)
        else:
            result = snapshot(repo, full_context, base=merge_base, tip=target['name'], only=only)
        result['branch'] = target['name']
        result['commits'] = _commits(root, merge_base, target['name'])
    result['target'] = {k: v for k, v in target.items() if k != 'path'}
    result['base'] = listed['base']
    return result


def snapshot(repo, full_context=False, base=None, tip=None, only=None):
    """Return JSON-ready local changes; truncation means the review is incomplete.

    By default: the working tree (and untracked files) against HEAD. `base` compares against that
    commit instead; with `tip` too, it compares two commits and leaves the working tree out.
    """
    root = Path(repo).resolve(strict=True)
    compare_base, compare_tip = base, tip
    deadline = time.monotonic() + _SECONDS
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
    env.update(GIT_OPTIONAL_LOCKS='0', GIT_LITERAL_PATHSPECS='1', GIT_ALLOW_PROTOCOL='',
               GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0', LC_ALL='C')
    options = ['-c', 'core.fsmonitor=false', '-c', 'core.untrackedCache=false',
               '-c', 'core.quotePath=true', '-c', 'diff.relative=false',
               '-c', 'diff.autoRefreshIndex=false']
    repo_key = hashlib.sha256(os.fsencode(os.path.normcase(root))).hexdigest()
    result = {'repoKey': repo_key, 'branch': '', 'files': [], 'truncated': False}
    context = ['-U1000000'] if full_context else []

    def git(*args, cap=_LIST_BYTES, codes=(0,)):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _Deadline
        with subprocess.Popen(['git', '--no-pager', *options, *args], cwd=root, env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as proc:
            timer = threading.Timer(remaining, proc.kill)
            timer.start()
            try:
                data = proc.stdout.read(cap + 1)
                clipped = len(data) > cap
                if clipped:
                    proc.kill()
                code = proc.wait()
                if time.monotonic() >= deadline:
                    raise _Deadline
                if not clipped and code not in codes:
                    raise ValueError('Could not read local Git checkout')
                return data[:cap], clipped, code
            finally:
                timer.cancel()

    try:
        top, _, _ = git('rev-parse', '--show-toplevel')
        if Path(os.fsdecode(top.removesuffix(b'\n'))).resolve() != root:
            raise ValueError('Expected the root of a Git checkout')
        # Git may otherwise invoke a configured clean/process filter when comparing
        # worktree bytes, even with --no-ext-diff and --no-textconv.
        keys, clipped, _ = git('config', '--null', '--name-only', '--get-regexp',
                               r'^filter\..*\.(clean|process|required)$', codes=(0, 1))
        if clipped:
            raise ValueError('Too many Git filters')
        for key in set(keys.split(b'\0')):
            if key:
                value = 'false' if key.endswith(b'.required') else ''
                options.extend(['-c', os.fsdecode(key) + '=' + value])

        branch, _, code = git('symbolic-ref', '-q', '--short', 'HEAD', codes=(0, 1))
        result['branch'] = branch.rstrip(b'\n').decode('utf8', 'replace') if not code else 'HEAD'
        if compare_base:
            base = compare_base.encode('ascii')
        else:
            base, _, code = git('rev-parse', '--verify', '-q', 'HEAD^{tree}', codes=(0, 1))
            if code:
                # The empty tree is built into Git. hash-object without -w does not store it.
                base, _, _ = git('hash-object', '-t', 'tree', '--stdin')
        diff = ['diff', '--no-ext-diff', '--no-textconv', '--no-color',
                '--ignore-submodules=dirty', '--submodule=short', '--find-renames',
                base.strip().decode('ascii'), *([compare_tip] if compare_tip else [])]
        raw, clipped, _ = git(*diff, '--name-status', '-z', '--')
        result['truncated'] |= clipped
        fields = iter(raw.split(b'\0')[:-1])
        entries = []
        statuses = {'R': 'renamed', 'A': 'added', 'D': 'deleted', 'M': 'modified',
                    'T': 'typechanged', 'U': 'unmerged'}
        for token in fields:
            kind = chr(token[0])
            old = next(fields, None) if kind == 'R' else None
            path = next(fields, None)
            if path is None:
                break
            entries.append((path, old, statuses.get(kind, 'modified'), False))

        # Two commits: no working tree, so no untracked files.
        others, clipped, _ = (b'', False, 0) if compare_tip else git('ls-files', '--others', '--exclude-standard',
                                                                      '--exclude=research/', '-z')
        result['truncated'] |= clipped
        for path in others.split(b'\0')[:-1]:
            parts = path.lower().split(b'/')
            if b'research' not in parts and parts[-1]:  # skip nested repositories (dir/)
                entries.append((path, None, 'added', True))

        budget, per_file = _TOTAL_BYTES, _PATCH_BYTES
        if only is not None:
            # One file the diff already lists (never an arbitrary path), with the larger whole-file limit.
            entries = [e for e in entries if e[0].decode('utf8', 'replace') == only]
            budget = per_file = _FILE_BYTES
        for path, old, status, untracked in entries:
            if len(result['files']) >= _FILES or budget <= 0:
                result['truncated'] = True
                break
            paths = [os.fsdecode(p) for p in (old, path) if p is not None]
            if untracked:
                file = root / paths[-1]
                # --no-index compares a final symlink as link text. Never pass
                # it a directory, device, or path through a symlinked parent.
                if (file.parent.resolve() != file.parent or
                        not (file.is_symlink() or file.is_file()) or
                        (not file.is_symlink() and file.resolve() != file)):
                    result['truncated'] = True
                    continue
                args = ['diff', '--no-index', '--no-ext-diff', '--no-textconv', '--no-color',
                        *context, '--', '/dev/null', './' + paths[-1]]
            else:
                args = [*diff, '--patch', *context, '--', *paths]
            patch, clipped, _ = git(*args, cap=min(budget, per_file), codes=(0, 1) if untracked else (0,))
            budget -= len(patch)
            result['truncated'] |= clipped
            result['files'].append({'path': path.decode('utf8', 'replace'),
                                    'oldPath': old.decode('utf8', 'replace') if old else None,
                                    'status': status, 'patch': patch.decode('utf8', 'replace'),
                                    'binary': any(line.startswith(b'Binary files ') for line in patch.splitlines()),
                                    'truncated': clipped})
    except _Deadline:
        result['truncated'] = True
    return result
