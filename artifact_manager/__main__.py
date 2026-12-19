"""Artifact Manager: review agent-generated work in a local browser.

    artifact-manager [serve] [--port 8877] [--workspace PATH]   run the local server (the default)
    artifact-manager watch ...                                  for agents: stream new comments
    artifact-manager comment ...                                for agents: reply and update comments
    artifact-manager guide                                      how coding agents should use it
"""
import argparse
import json
from pathlib import Path
import sys
import urllib.request

from . import agent

COMMANDS = ("serve", "watch", "comment", "guide")


def running(port):
    """The health record of an Artifact Manager already serving on this port, or None."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as response:
            data = json.load(response)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("app") == "artifact-manager" else None


def serve(args, parser):
    from .catalog import Catalog
    from .server import make_server
    from .storage import Comments

    def reuse(info):
        # Several agent sessions share one server: say so and leave it running.
        print(f"Artifact Manager is already running: http://127.0.0.1:{args.port}/ "
              f"(pid {info.get('pid')}, repository {info.get('repo')}). Reusing it.", flush=True)

    info = args.port and running(args.port)
    if info:
        return reuse(info)
    catalog = Catalog(args.workspace / "templates")
    comments = Comments(args.workspace / "review.sqlite3")
    try:
        server = make_server(args.port, catalog, comments, args.repo)
    except OSError as error:
        info = running(args.port)   # another session may have started it a moment ago
        if info:
            return reuse(info)
        sys.exit(f"Port {args.port} is in use by another program ({error}). Stop it, or pass --port; "
                 "don't start Artifact Manager on a second port while one is already running.")
    with server:
        print(f"Artifact Manager: http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def build_parser():
    parser = argparse.ArgumentParser(prog="artifact-manager", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    subparsers = parser.add_subparsers(dest="cmd", metavar="{serve,watch,comment,guide}")
    s = subparsers.add_parser("serve", help="run the local server (the default)")
    s.add_argument("--port", type=int, default=8877, help="loopback HTTP port (default: 8877)")
    s.add_argument("--workspace", type=Path, default=Path.home() / ".artifact-manager",
                   help="local data directory (default: ~/.artifact-manager)")
    s.add_argument('--repo', type=Path, default=Path.cwd(), help='Git checkout to review (default: current directory)')
    s.set_defaults(run=serve)
    agent.add_parsers(subparsers)
    return parser


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    # No command, or only server options, means serve.
    if not argv or (argv[0] not in COMMANDS and argv[0] not in ("-h", "--help")):
        argv = ["serve", *argv]
    parser = build_parser()
    args = parser.parse_args(argv)
    args.run(args, parser)


if __name__ == "__main__":
    main()
