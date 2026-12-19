"""The Git repositories one server reviews.

One Artifact Manager server serves every session and every project. The repository it was started in
is the primary one; running `artifact-manager` in another project while the server is up registers
that project here instead of starting a second server. The list is kept in the workspace, so it
survives restarts.

GitHub diff views (see local_diff.targets) are identified per repository: the primary repository's
views keep their plain ids ("local", "wt.<folder>", "br.<branch>"), and another repository's views are
prefixed with its slug ("shop.local", "shop.br.feature~retry").
"""
import json
import os
from pathlib import Path
import re
import threading

from . import local_diff

_RESERVED = {'local', 'wt', 'br'}


def toplevel(path):
    """The root of the Git checkout at `path`, or None."""
    top = local_diff._run(path, 'rev-parse', '--show-toplevel')
    return Path(top).resolve() if top else None


def _common_dir(path):
    common = local_diff._run(path, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    return os.path.normcase(str(Path(common).resolve())) if common else None


class Repos:
    def __init__(self, primary, store=None):
        self.primary = Path(primary).resolve()
        self.store = Path(store) if store else None
        self._lock = threading.Lock()
        self._items = []          # [{'slug', 'path'}], the primary first
        saved = []
        if self.store and self.store.is_file():
            try:
                saved = json.loads(self.store.read_text(encoding='utf-8')).get('repos', [])
            except (OSError, ValueError, AttributeError):
                saved = []
        self._items.append({'slug': '', 'path': self.primary})
        for entry in saved:
            if isinstance(entry, dict) and isinstance(entry.get('path'), str) and isinstance(entry.get('slug'), str):
                path = Path(entry['path'])
                if path != self.primary and re.fullmatch(r'[A-Za-z0-9_-]{1,40}', entry['slug']):
                    self._items.append({'slug': entry['slug'], 'path': path})

    def _save(self):
        if not self.store:
            return
        data = {'repos': [{'slug': r['slug'], 'path': str(r['path'])} for r in self._items[1:]]}
        self.store.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store.with_suffix('.tmp')
        tmp.write_text(json.dumps(data, indent=2), encoding='utf-8')
        tmp.replace(self.store)

    def _slug_for(self, path):
        base = re.sub(r'[^A-Za-z0-9_-]+', '-', path.name).strip('-')[:32] or 'repo'
        if base.lower() in _RESERVED:
            base += '-repo'
        taken = {r['slug'] for r in self._items}
        slug, n = base, 2
        while slug in taken:
            slug, n = f'{base}-{n}', n + 1
        return slug

    def listing(self):
        with self._lock:
            return [dict(r) for r in self._items]

    def add(self, path):
        """Register the checkout at `path`. Returns (status, slug, owner) where status is 'added',
        'listed' (already there) or 'worktree' (a worktree of a listed repository, shown under it)."""
        root = toplevel(path)
        if root is None:
            raise ValueError('Not a Git checkout: %s' % path)
        common = _common_dir(root)
        with self._lock:
            for r in self._items:
                if os.path.normcase(str(r['path'])) == os.path.normcase(str(root)):
                    return 'listed', r['slug'], r['path']
            for r in self._items:
                if common and _common_dir(r['path']) == common:
                    return 'worktree', r['slug'], r['path']
            slug = self._slug_for(root)
            self._items.append({'slug': slug, 'path': root})
            self._save()
            return 'added', slug, root

    def remove(self, slug):
        with self._lock:
            before = len(self._items)
            self._items = [r for r in self._items if not (r['slug'] == slug and r['path'] != self.primary)]
            if len(self._items) == before:
                raise LookupError('No repository %r (the primary repository cannot be removed)' % slug)
            self._save()

    def targets(self):
        """Every repository's views, for the diff page's menu."""
        repos, targets, base = [], [], None
        for r in self.listing():
            if not r['path'].is_dir():
                repos.append({'slug': r['slug'], 'name': r['path'].name, 'path': str(r['path']),
                              'primary': not r['slug'], 'missing': True})
                continue
            listed = local_diff.targets(r['path'])
            prefix = r['slug'] + '.' if r['slug'] else ''
            repos.append({'slug': r['slug'], 'name': r['path'].name, 'path': str(r['path']),
                          'primary': not r['slug'], 'base': listed['base']})
            if not r['slug']:
                base = listed['base']
            for t in listed['targets']:
                targets.append({**t, 'id': prefix + t['id'], 'repo': r['slug'], 'repoName': r['path'].name})
        return {'base': base, 'repos': repos, 'targets': targets}

    def snapshot(self, target_id, full_context=False, only=None):
        """The diff of one listed view; unknown ids raise LookupError."""
        for r in sorted(self.listing(), key=lambda r: -len(r['slug'])):
            prefix = r['slug'] + '.' if r['slug'] else ''
            if r['slug'] and not target_id.startswith(prefix):
                continue
            rest = target_id[len(prefix):]
            if not r['slug'] and rest.split('.', 1)[0] not in _RESERVED:
                continue
            result = local_diff.snapshot_target(r['path'], rest, full_context=full_context, only=only)
            result['target'] = {**result['target'], 'id': target_id, 'repo': r['slug'], 'repoName': r['path'].name}
            return result
        raise LookupError('Unknown diff target')
