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

_STATUSES = {'R': 'renamed', 'A': 'added', 'D': 'deleted', 'M': 'modified', 'T': 'typechanged', 'U': 'unmerged'}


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
    if done.returncode not in codes:
        return None
    return done.stdout.decode('utf8', 'replace').strip()


def _slug(name):
    return ''.join(c if c.isalnum() or c in '._-' else '~' for c in name)[:100]


def _worktrees(root):
    """Every non-bare worktree of the repository: its path, folder name, branch and number of changes."""
    listing = _run(root, 'worktree', 'list', '--porcelain') or ''
    worktrees = []
    for block in listing.split('\n\n'):
        fields = {}
        for line in block.splitlines():
            key, _, value = line.partition(' ')
            fields[key] = value
        if 'worktree' not in fields or 'bare' in fields:
            continue
        path = Path(fields['worktree']).resolve()
        branch = fields.get('branch', '').removeprefix('refs/heads/') or None
        status = _run(path, 'status', '--porcelain=v1', '--untracked-files=normal')
        changes = None if status is None else len(status.splitlines())
        worktrees.append({'path': path, 'name': path.name, 'branch': branch, 'changes': changes})
    return worktrees


def _base_branch(root):
    """The branch a branch's diff is taken against, or None.

    The base is the remote's main branch, as on GitHub: a branch's diff is what its pull request would
    show, and local main shows the commits not pushed yet. It is the remote as of the last fetch (this
    never fetches). Without a remote, the local main branch.
    """
    head = _run(root, 'symbolic-ref', '-q', '--short', 'refs/remotes/origin/HEAD', codes=(0, 1))
    candidates = [head] if head else []
    candidates += ['origin/main', 'origin/master', 'main', 'master']
    for candidate in candidates:
        if _run(root, 'rev-parse', '--verify', '-q', candidate + '^{commit}', codes=(0, 1)):
            return candidate
    return None


def targets(repo):
    """What can be reviewed in this repository, for the diff page's sidebar.

    - one "uncommitted" entry per worktree: its changes against its own HEAD;
    - one "branch" entry per local branch: everything since it left the base branch, including the
      uncommitted changes of the worktree it is checked out in, if any.
    Each has a stable id; the server only ever diffs a target it listed here.
    """
    root = Path(repo).resolve(strict=True)
    worktrees = _worktrees(root)
    base = _base_branch(root)
    branches = (_run(root, 'for-each-ref', '--format=%(refname:short)', 'refs/heads') or '').splitlines()
    checked_out = {w['branch']: w['path'] for w in worktrees if w['branch']}
    result = {'base': base, 'targets': []}
    for w in worktrees:
        own = w['path'] == root
        result['targets'].append({'id': 'local' if own else 'wt.' + _slug(w['name']), 'kind': 'uncommitted',
                                  'name': w['name'], 'branch': w['branch'], 'changes': w['changes'],
                                  'path': str(w['path']), 'current': own})
    for name in branches:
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


class _Git:
    """Git commands for one snapshot: one shared deadline, capped output, no hooks, filters or drivers."""

    def __init__(self, root):
        self.root = root
        self.deadline = time.monotonic() + _SECONDS
        self.env = _git_env()
        self.env.update(GIT_LITERAL_PATHSPECS='1', GIT_ALLOW_PROTOCOL='')
        self.options = ['-c', 'core.fsmonitor=false', '-c', 'core.untrackedCache=false',
                        '-c', 'core.quotePath=true', '-c', 'diff.relative=false',
                        '-c', 'diff.autoRefreshIndex=false']

    def __call__(self, *args, cap=None, codes=(0,)):
        """(stdout bytes cut to `cap`, whether they were cut, exit code). Raises _Deadline when out of time."""
        if cap is None:
            cap = _LIST_BYTES
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise _Deadline
        with subprocess.Popen(['git', '--no-pager', *self.options, *args], cwd=self.root, env=self.env,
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
                if time.monotonic() >= self.deadline:
                    raise _Deadline
                if not clipped and code not in codes:
                    raise ValueError('Could not read local Git checkout')
                return data[:cap], clipped, code
            finally:
                timer.cancel()

    def disable_filters(self):
        """Turn off every configured clean/process filter for the commands that follow.

        Git may otherwise invoke one when comparing worktree bytes, even with --no-ext-diff and
        --no-textconv.
        """
        keys, clipped, _ = self('config', '--null', '--name-only', '--get-regexp',
                                r'^filter\..*\.(clean|process|required)$', codes=(0, 1))
        if clipped:
            raise ValueError('Too many Git filters')
        for key in set(keys.split(b'\0')):
            if key:
                value = 'false' if key.endswith(b'.required') else ''
                self.options.extend(['-c', os.fsdecode(key) + '=' + value])


def _changed_files(git, diff):
    """(path, old path, status, untracked) for each file `diff` changes, and whether the list was cut."""
    raw, clipped, _ = git(*diff, '--name-status', '-z', '--')
    fields = iter(raw.split(b'\0')[:-1])
    entries = []
    for token in fields:
        kind = chr(token[0])
        old = next(fields, None) if kind == 'R' else None
        path = next(fields, None)
        if path is None:
            break
        entries.append((path, old, _STATUSES.get(kind, 'modified'), False))
    return entries, clipped


def _untracked_files(git):
    """Untracked, not ignored files as (path, None, 'added', True), and whether the list was cut."""
    others, clipped, _ = git('ls-files', '--others', '--exclude-standard', '--exclude=research/', '-z')
    entries = []
    for path in others.split(b'\0')[:-1]:
        parts = path.lower().split(b'/')
        if b'research' not in parts and parts[-1]:  # skip nested repositories (dir/)
            entries.append((path, None, 'added', True))
    return entries, clipped


def _is_plain_file(file):
    """True for a regular file or a final symlink reached without any symlinked parent folder.

    --no-index compares a final symlink as link text. Never pass it a directory, device, or path
    through a symlinked parent.
    """
    if file.parent.resolve() != file.parent:
        return False
    if file.is_symlink():
        return True
    return file.is_file() and file.resolve() == file


def snapshot(repo, full_context=False, base=None, tip=None, only=None):
    """Return JSON-ready local changes; truncation means the review is incomplete.

    By default: the working tree (and untracked files) against HEAD. `base` compares against that
    commit instead; with `tip` too, it compares two commits and leaves the working tree out.
    """
    root = Path(repo).resolve(strict=True)
    git = _Git(root)
    repo_key = hashlib.sha256(os.fsencode(os.path.normcase(root))).hexdigest()
    result = {'repoKey': repo_key, 'branch': '', 'files': [], 'truncated': False}
    context = ['-U1000000'] if full_context else []

    try:
        top, _, _ = git('rev-parse', '--show-toplevel')
        if Path(os.fsdecode(top.removesuffix(b'\n'))).resolve() != root:
            raise ValueError('Expected the root of a Git checkout')
        git.disable_filters()

        branch, _, code = git('symbolic-ref', '-q', '--short', 'HEAD', codes=(0, 1))
        result['branch'] = 'HEAD' if code else branch.rstrip(b'\n').decode('utf8', 'replace')
        if base:
            base_rev = base.encode('ascii')
        else:
            base_rev, _, code = git('rev-parse', '--verify', '-q', 'HEAD^{tree}', codes=(0, 1))
            if code:
                # The empty tree is built into Git. hash-object without -w does not store it.
                base_rev, _, _ = git('hash-object', '-t', 'tree', '--stdin')
        diff = ['diff', '--no-ext-diff', '--no-textconv', '--no-color',
                '--ignore-submodules=dirty', '--submodule=short', '--find-renames',
                base_rev.strip().decode('ascii'), *([tip] if tip else [])]
        entries, clipped = _changed_files(git, diff)
        result['truncated'] |= clipped
        if not tip:  # two commits have no working tree, so no untracked files
            untracked, clipped = _untracked_files(git)
            entries += untracked
            result['truncated'] |= clipped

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
                if not _is_plain_file(root / paths[-1]):
                    result['truncated'] = True
                    continue
                args = ['diff', '--no-index', '--no-ext-diff', '--no-textconv', '--no-color',
                        *context, '--', '/dev/null', './' + paths[-1]]
                codes = (0, 1)
            else:
                args = [*diff, '--patch', *context, '--', *paths]
                codes = (0,)
            patch, clipped, _ = git(*args, cap=min(budget, per_file), codes=codes)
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
