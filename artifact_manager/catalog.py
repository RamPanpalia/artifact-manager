"""Discover and validate declarative template packs."""
import json
import re
from pathlib import Path

BUILTINS = Path(__file__).with_name("templates")
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
HTML_FILE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\.html")
# Optional template.json settings and their defaults. A template without its own page sidebar gets
# the overlay page list; one without its own way of commenting gets comments on selected text.
OPTIONS = {"sidebar": ("overlay", "own"), "comments": ("text", "items")}


class Catalog:
    def __init__(self, custom_root):
        self.custom_root = Path(custom_root)

    def _load_pack(self, folder):
        if not IDENTIFIER.fullmatch(folder.name):
            raise ValueError("invalid template ID")
        manifest = json.loads((folder / "template.json").read_text(encoding="utf-8"))
        name = manifest["name"]
        version = manifest["version"]
        if not isinstance(name, str) or not name.strip() or len(name) > 100 or type(version) is not int or version < 1:
            raise ValueError("invalid template metadata")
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
        options = {}
        for key, allowed in OPTIONS.items():
            options[key] = manifest.get(key, allowed[0])
            if options[key] not in allowed:
                raise ValueError(f"{key} must be one of: {', '.join(allowed)}")
        return name.strip(), version, pages, options

    def discover(self):
        packs, errors = {}, []
        for root in (BUILTINS, self.custom_root):
            if not root.is_dir():
                continue
            for folder in sorted(root.iterdir()):
                if not folder.is_dir():
                    continue
                try:
                    if folder.is_symlink() or folder.resolve().parent != root.resolve() or folder.name in packs:
                        raise ValueError("duplicate or external template folder")
                    packs[folder.name] = self._load_pack(folder)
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

    def document(self, template, page):
        packs, _ = self.discover()
        if template in packs and page in packs[template][2]:
            return packs[template][2][page][1]
        return None
