"""Artifact Manager: review agent-generated work in a local browser.

    artifact-manager [serve] [--port 8877] [--workspace PATH]   run the local server (the default); if it is
                                                                already running, add this repository to it
    artifact-manager restart                                    restart the server with this checkout's code
    artifact-manager repos [--remove SLUG]                      the repositories the server reviews
    artifact-manager watch ...                                  for agents: stream new comments
    artifact-manager search WORDS                               find artifacts by title, group and text
    artifact-manager comment ...                                for agents: reply and update comments
    artifact-manager guide                                      how coding agents should use it
"""
import argparse
import json
import os
from pathlib import Path
import signal
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from .agent import commands as agent_commands

COMMANDS = ("serve", "restart", "repos", "watch", "search", "comment", "guide")


def running(port):
    """The health record of an Artifact Manager already serving on this port, or None."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as response:
            data = json.load(response)
    except (OSError, ValueError):
        return None
    if isinstance(data, dict) and data.get("app") == "artifact-manager":
        return data
    return None


def cli_request(port, method, path, body=None):
    """A request for the running server's CLI-only endpoints, which need the CLI header."""
    data = json.dumps(body).encode() if body is not None else None
    return urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method,
                                  headers={"Content-Type": "application/json", "X-Artifact-Manager": "cli"})


def control(port, method, path, body=None):
    """Call the running server's CLI-only endpoints (repositories, shutdown); exits on an HTTP error."""
    try:
        with urllib.request.urlopen(cli_request(port, method, path, body), timeout=15) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        message = json.loads(error.read() or b"{}").get("error") or str(error)
        sys.exit(f"artifact-manager: {message}")


def register(port, repo):
    """Add `repo` to the server already running on `port`, so its diffs are reviewed there too."""
    result = control(port, "POST", "/api/repos", {"path": str(Path(repo).resolve())})
    path = result["path"]
    if result["status"] == "added":
        detail = f"Added {path} to it; pick it from the menu on the GitHub diff page."
    elif result["status"] == "worktree":
        detail = (f"This checkout is a worktree of {path}, which it already reviews; pick it from the menu "
                  f"on the GitHub diff page.")
    else:
        detail = f"It already reviews {path}."
    print(f"Artifact Manager is already running: http://127.0.0.1:{port}/. {detail}", flush=True)


def serve(args, parser):
    from .catalog import Catalog
    from .diff.repos import Repos
    from .server import make_server
    from .comments.storage import Comments

    args.repo = args.repo or Path.cwd()
    if args.port and running(args.port):
        # One server for every session and project: add this repository to it instead of starting another.
        return register(args.port, args.repo)
    catalog = Catalog(args.workspace / "templates")
    comments = Comments(args.workspace / "review.sqlite3")
    repos = Repos(args.repo, args.workspace / "repos.json")
    try:
        server = make_server(args.port, catalog, comments, repos=repos)
    except OSError as error:
        if running(args.port):      # another session may have started it a moment ago
            return register(args.port, args.repo)
        sys.exit(f"Port {args.port} is in use by another program ({error}). Stop it, or pass --port; "
                 "don't start Artifact Manager on a second port while one is already running.")
    with server:
        print(f"Artifact Manager: http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def stop(port, info):
    """Stop the server on `port`, whose health record is `info`, and wait until it has stopped."""
    try:
        urllib.request.urlopen(cli_request(port, "POST", "/api/shutdown", {}), timeout=15).close()
    except urllib.error.HTTPError as error:
        if error.code != 404 or not isinstance(info.get("pid"), int):
            raise
        # A server from before `restart` existed has no shutdown endpoint; stop it by the pid it reports.
        os.kill(info["pid"], signal.SIGTERM)
    deadline = time.monotonic() + 15
    while running(port):
        if time.monotonic() > deadline:
            sys.exit(f"artifact-manager: the server on port {port} (pid {info.get('pid')}) did not stop.")
        time.sleep(0.2)
    print(f"Stopped the server on port {port} (pid {info.get('pid')}).", flush=True)


def restart(args, parser):
    """Stop the server on this port and start it again with this checkout's code (same port and workspace)."""
    info = running(args.port)
    if info:
        stop(args.port, info)
        if args.repo is None and info.get("repo"):
            args.repo = Path(info["repo"])   # keep the repository it was reviewing unless --repo says otherwise
    serve(args, parser)


def repos_command(args, parser):
    if not running(args.port):
        sys.exit(f"artifact-manager: no server on port {args.port}. Start it with `artifact-manager`.")
    if args.remove:
        control(args.port, "DELETE", "/api/repos?slug=" + urllib.parse.quote(args.remove))
    with urllib.request.urlopen(f"http://127.0.0.1:{args.port}/api/repos", timeout=5) as response:
        for repo in json.load(response):
            print("%-20s %s" % (repo["slug"] or "(primary)", repo["path"]))


def add_server_options(parser):
    """The options of `serve`, which `restart` shares."""
    parser.add_argument("--port", type=int, default=8877, help="loopback HTTP port (default: 8877)")
    parser.add_argument("--workspace", type=Path, default=Path.home() / ".artifact-manager",
                        help="local data directory (default: ~/.artifact-manager)")
    parser.add_argument("--repo", type=Path, default=None,
                        help="Git checkout to review "
                             "(default: current directory; for restart, the one being reviewed)")


def build_parser():
    parser = argparse.ArgumentParser(prog="artifact-manager", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    subparsers = parser.add_subparsers(dest="cmd", metavar="{%s}" % ",".join(COMMANDS))

    serve_parser = subparsers.add_parser("serve", help="run the local server (the default)")
    add_server_options(serve_parser)
    serve_parser.set_defaults(run=serve)

    restart_parser = subparsers.add_parser("restart",
                                           help="restart the server with this checkout's code, on the same port")
    add_server_options(restart_parser)
    restart_parser.set_defaults(run=restart)

    repos_parser = subparsers.add_parser("repos", help="list the repositories the server reviews, or remove one")
    repos_parser.add_argument("--port", type=int, default=8877)
    repos_parser.add_argument("--remove", metavar="SLUG", help="stop reviewing this repository")
    repos_parser.set_defaults(run=repos_command)

    agent_commands.add_parsers(subparsers)
    return parser


def main(argv=None):
    # A piped stdout on Windows is cp1252, which can't write an emoji or most scripts; agents read UTF-8.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    argv = sys.argv[1:] if argv is None else list(argv)
    # No command, or only server options, means serve.
    if not argv or (argv[0] not in COMMANDS and argv[0] not in ("-h", "--help")):
        argv = ["serve", *argv]
    parser = build_parser()
    args = parser.parse_args(argv)
    args.run(args, parser)


if __name__ == "__main__":
    main()
