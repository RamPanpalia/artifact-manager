"""Loopback HTTP adapter for the preview."""
import json
import os
import socket
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import search, versions, viewer
from .comments import original_comments
from .diff.repos import Repos

APP_ID = "artifact-manager"
# Requests that change the server itself (register a repository, shut down) come from the CLI, which sends
# this header; a web page can't send it to another origin without a CORS preflight, which is never allowed.
CLI_HEADER = "X-Artifact-Manager"
LOCAL_DIFF_PATHS = ("/api/local-diff", "/api/local-diff/targets")


class _Server(ThreadingHTTPServer):
    """One server per port. On Windows, SO_REUSEADDR (Python's default for HTTP servers) lets a second
    process bind a port that is already serving, so two servers would run side by side with separate
    state; claim the port exclusively instead."""
    daemon_threads = True
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def _local_diff_query_allowed(query):
    """Whether a local diff request asks only for what the page itself asks for."""
    if not set(query) <= {"context", "target", "file"}:
        return False
    if query.get("context", ["full"]) != ["full"] or len(query.get("target", ["local"])) != 1:
        return False
    # One file at a time, and only with its full context.
    return "file" not in query or ("context" in query and len(query["file"]) == 1)


def make_server(port, catalog, comments, repo=None, repos=None):
    repos = repos or Repos(Path(repo or Path.cwd()))
    repo = repos.primary
    pages = viewer.Pages(catalog)
    searcher = search.Search(pages)
    leases = original_comments.Leases()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status, content, media, policy=None):
            self.send_response(status)
            self.send_header("Content-Type", media)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if policy:
                self.send_header("Content-Security-Policy", policy)
            self.end_headers()
            self.wfile.write(content)

        def _json(self, status, data):
            self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _payload(self):
            if self.headers.get_content_type() != "application/json":
                raise ValueError("expected a JSON request")
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 32768:
                raise ValueError("invalid request size")
            result = json.loads(self.rfile.read(length))
            if not isinstance(result, dict):
                raise ValueError("expected a JSON object")
            return result

        def _is_local(self, method):
            """Whether the request comes from the local viewer: its Host, and its Origin for changes."""
            port = self.server.server_port
            host = self.headers.get("Host")
            if host not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
                return False
            origin = self.headers.get("Origin")
            return method == "GET" or origin is None or origin == "http://" + host

        def _serve_local_diff(self, path, query):
            # Only targets the server lists itself (worktrees and branches of the configured
            # repository); the page never passes a path.
            if self.headers.get("Sec-Fetch-Site") == "cross-site" or not _local_diff_query_allowed(query):
                return self._json(403, {"error": "Use the configured local repository"})
            if path.endswith("/targets"):
                return self._json(200, repos.targets())
            try:
                snapshot = repos.snapshot(query.get("target", ["local"])[0], full_context="context" in query,
                                          only=query.get("file", [None])[0])
            except LookupError as error:
                return self._json(404, {"error": str(error)})
            except ValueError as error:
                return self._json(409, {"error": str(error)})
            return self._json(200, snapshot)

        def _serve_get(self, path, query):
            """Answer a GET request; False when nothing serves the path."""
            if path == "/api/health":
                # Lets `artifact-manager` find a server that is already running and reuse it.
                self._json(200, {"app": APP_ID, "pid": os.getpid(), "repo": str(repo), "repos": len(repos.listing())})
                return True
            if path == "/api/repos":
                self._json(200, [{"slug": r["slug"], "path": str(r["path"])} for r in repos.listing()])
                return True
            if path in LOCAL_DIFF_PATHS:
                self._serve_local_diff(path, query)
                return True
            if viewer.serve(self, path, query, pages, comments):
                return True
            if path == "/api/catalog":
                self._json(200, catalog.listing())
                return True
            return False

        def _serve_cli(self, method, path, query):
            """Answer a request from the CLI; False when nothing serves it."""
            if path == "/api/shutdown" and method == "POST":
                # `artifact-manager restart`: answer, then stop serving so the new server can bind.
                self._json(200, {"stopping": os.getpid()})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return True
            if path == "/api/repos" and method == "POST":
                data = self._payload()
                if not isinstance(data.get("path"), str) or not Path(data["path"]).is_absolute():
                    raise ValueError("an absolute path is required")
                status, slug, owner = repos.add(Path(data["path"]))
                self._json(200, {"status": status, "slug": slug, "path": str(owner)})
                return True
            if path == "/api/repos" and method == "DELETE":
                slug = query.get("slug", [""])[0]
                repos.remove(slug)
                self._json(200, {"removed": slug})
                return True
            return False

        def _dispatch(self, method):
            try:
                if not self._is_local(method):
                    return self._json(403, {"error": "request must come from the local viewer"})
                url = urlsplit(self.path)
                path = url.path
                query = parse_qs(url.query, keep_blank_values=True)
                if original_comments.handle(self, method, path, query, comments, pages, leases):
                    return
                if versions.handle(self, method, path, query, comments, pages):
                    return
                if search.handle(self, method, path, query, searcher, comments):
                    return
                if method == "GET":
                    handled = self._serve_get(path, query)
                elif self.headers.get(CLI_HEADER) == "cli":
                    handled = self._serve_cli(method, path, query)
                else:
                    handled = False
                if not handled:
                    self._json(404, {"error": "not found"})
            except LookupError as error:
                return self._json(404, {"error": str(error)})
            except ValueError as error:
                return self._json(400, {"error": str(error)})
            except ConnectionError:
                # Navigation and cancelled requests can close the socket mid-response.
                return
            except (OSError, sqlite3.Error):
                return self._json(500, {"error": "could not access the local workspace"})

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def do_DELETE(self):
            self._dispatch("DELETE")

        def do_PATCH(self):
            self._dispatch("PATCH")

    return _Server(("127.0.0.1", port), Handler)
