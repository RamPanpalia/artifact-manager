"""Loopback HTTP adapter for the preview."""
import json
import os
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import sqlite3
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from . import original_comments, viewer
from .repos import Repos


def text_field(data, key, size):
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > size:
        raise ValueError("invalid " + key)
    return value.strip() or None


APP_ID = "artifact-manager"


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


# Requests that change the server itself (register a repository, shut down) come from the CLI, which sends
# this header; a web page can't send it to another origin without a CORS preflight, which is never allowed.
CLI_HEADER = "X-Artifact-Manager"


def make_server(port, catalog, comments, repo=None, repos=None):
    repos = repos or Repos(Path(repo or Path.cwd()))
    repo = repos.primary
    pages = viewer.Pages(catalog)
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

        def _dispatch(self, method):
            try:
                port = self.server.server_port
                hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
                host = self.headers.get("Host")
                origin = self.headers.get("Origin")
                if host not in hosts or (method != "GET" and origin is not None and origin != "http://" + host):
                    return self._json(403, {"error": "request must come from the local viewer"})
                path = urlsplit(self.path).path
                query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                if original_comments.handle(self, method, path, query, comments, pages, leases):
                    return
                if method == "GET":
                    if path == "/api/health":
                        # Lets `artifact-manager` find a server that is already running and reuse it.
                        return self._json(200, {"app": APP_ID, "pid": os.getpid(), "repo": str(repo),
                                                "repos": len(repos.listing())})
                    if path == "/api/repos":
                        return self._json(200, [{"slug": r["slug"], "path": str(r["path"])} for r in repos.listing()])
                    if path in ('/api/local-diff', '/api/local-diff/targets'):
                        # Only targets the server lists itself (worktrees and branches of the configured
                        # repository); the page never passes a path.
                        allowed = (set(query) <= {'context', 'target', 'file'} and query.get('context', ['full']) == ['full']
                                   and len(query.get('target', ['local'])) == 1
                                   and ('file' not in query or ('context' in query and len(query['file']) == 1)))
                        if self.headers.get('Sec-Fetch-Site') == 'cross-site' or not allowed:
                            return self._json(403, {'error': 'Use the configured local repository'})
                        from . import local_diff
                        if path.endswith('/targets'):
                            return self._json(200, repos.targets())
                        try:
                            return self._json(200, repos.snapshot(
                                query.get('target', ['local'])[0], full_context='context' in query,
                                only=query.get('file', [None])[0]))
                        except LookupError as error:
                            return self._json(404, {'error': str(error)})
                        except ValueError as error:
                            return self._json(409, {'error': str(error)})
                    if viewer.serve(self, path, query, pages, comments):
                        return
                    if path == "/api/catalog":
                        return self._json(200, catalog.listing())
                elif path in ("/api/repos", "/api/shutdown") and self.headers.get(CLI_HEADER) == "cli":
                    if path == "/api/shutdown" and method == "POST":
                        # `artifact-manager restart`: answer, then stop serving so the new server can bind.
                        self._json(200, {"stopping": os.getpid()})
                        threading.Thread(target=self.server.shutdown, daemon=True).start()
                        return
                    if path == "/api/repos" and method == "POST":
                        data = self._payload()
                        if not isinstance(data.get("path"), str) or not Path(data["path"]).is_absolute():
                            raise ValueError("an absolute path is required")
                        status, slug, owner = repos.add(Path(data["path"]))
                        return self._json(200, {"status": status, "slug": slug, "path": str(owner)})
                    if path == "/api/repos" and method == "DELETE":
                        repos.remove(query.get("slug", [""])[0])
                        return self._json(200, {"removed": query.get("slug", [""])[0]})
                return self._json(404, {"error": "not found"})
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
