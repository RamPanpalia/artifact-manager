"""Discover and validate declarative template packs."""
import json
import os
import re
from pathlib import Path

BUILTINS = Path(__file__).with_name("templates")
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
HTML_FILE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\.html")
# Optional template.json settings and their defaults. A template without its own page sidebar gets
# the overlay page list; one without its own way of commenting gets comments on selected text.
OPTIONS = {"sidebar": ("overlay", "own"), "comments": ("text", "items")}


def _read_manifest(folder):
    return json.loads((folder / "template.json").read_text(encoding="utf-8"))


def _state(root):
    """What tells whether anything in a templates folder changed: every file's name, time and size."""
    if not root.is_dir():
        return None
    state = []
    try:
        with os.scandir(root) as folders:
            for folder in folders:
                if not folder.is_dir():
                    continue
                with os.scandir(folder) as files:
                    stats = [(file.name, file.stat(follow_symlinks=False)) for file in files]
                state.append((folder.name, folder.is_symlink(),
                              sorted((name, stat.st_mtime_ns, stat.st_size) for name, stat in stats)))
    except OSError:
        return object()  # a folder that can't be read, or is changing: equal to nothing, so read it again
    return sorted(state)


class Catalog:
    def __init__(self, custom_root):
        self.custom_root = Path(custom_root)
        self._found = None  # the state of both folders, and what discover() found in them

    def _load_pack(self, folder):
        if not IDENTIFIER.fullmatch(folder.name):
            raise ValueError("invalid template ID")
        manifest = _read_manifest(folder)
        name = manifest["name"]
        version = manifest["version"]
        if not isinstance(name, str) or not name.strip() or len(name) > 100 or type(version) is not int or version < 1:
            raise ValueError("invalid template metadata")
        pages = self._load_pages(folder, manifest)
        options = {}
        for key, allowed in OPTIONS.items():
            options[key] = manifest.get(key, allowed[0])
            if options[key] not in allowed:
                raise ValueError(f"{key} must be one of: {', '.join(allowed)}")
        return name.strip(), version, pages, options

    @staticmethod
    def _load_pages(folder, manifest):
        pages = {}
        for page in manifest["pages"]:
            key, title, filename = page["id"], page["title"], page["file"]
            if (not isinstance(key, str) or not IDENTIFIER.fullmatch(key) or key in pages
                    or not isinstance(title, str) or not title.strip() or len(title) > 160
                    or not isinstance(filename, str) or not HTML_FILE.fullmatch(filename)):
                raise ValueError("invalid or duplicate page")
            path = (folder / filename).resolve()
            if path.parent != folder.resolve() or not path.is_file():
                raise ValueError("missing or external page file")
            pages[key] = (title.strip(), path)
        if not pages:
            raise ValueError("template has no preview pages")
        return pages

    def _extend_pack(self, pack, folder):
        """Add a workspace folder's pages to the bundled template it is named after.

        Pages made from a bundled template live there (its template.json needs only "pages"), so they
        are served at /pages/<template>/<page>.html with the template's settings.
        """
        name, version, pages, options = pack
        added = self._load_pages(folder, _read_manifest(folder))
        clash = set(added) & set(pages)
        if clash:
            raise ValueError("page id already used by the template: " + ", ".join(sorted(clash)))
        return name, version, {**pages, **added}, options

    def _load_folder(self, root, folder, packs):
        if folder.is_symlink() or folder.resolve().parent != root.resolve():
            raise ValueError("external template folder")
        if root != BUILTINS and folder.name in packs:
            return self._extend_pack(packs[folder.name], folder)
        return self._load_pack(folder)

    def discover(self):
        """The template packs by id, and the errors of invalid ones.

        Every request asks, so the folders are read again only after a change; until then the result is
        the same object. Taking the state first means a change during the read is seen the next time.
        """
        state = (_state(BUILTINS), _state(self.custom_root))
        found = self._found
        if found is None or found[0] != state:
            found = self._found = (state, self._read())
        return found[1]

    def _read(self):
        packs, errors = {}, []
        for root in (BUILTINS, self.custom_root):
            if not root.is_dir():
                continue
            for folder in sorted(root.iterdir()):
                if not folder.is_dir():
                    continue
                try:
                    packs[folder.name] = self._load_folder(root, folder, packs)
                except (OSError, ValueError, KeyError, TypeError) as error:
                    if root == BUILTINS:
                        raise
                    errors.append({"template": folder.name, "error": str(error)})
        return packs, errors

    def listing(self):
        packs, errors = self.discover()
        return {"templates": [
            {"id": key, "name": name, "version": version, **options,
             "pages": [{"id": page, "title": title} for page, (title, _) in pages.items()]}
            for key, (name, version, pages, options) in packs.items()
        ], "warnings": errors}
