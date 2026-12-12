#!/usr/bin/env python3
"""Serve Where Work Pays in Virginia locally for preview.

The configured port is a preference, not a demand: if it is taken, the
next free port (up to 10 attempts) is used and the actual URL is printed
loudly. Nothing holding a port is ever killed.

Usage:
    python3 tools/serve.py [--port 8765]
"""

from __future__ import annotations

import argparse
import http.server
import socket
from functools import partial
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PORT = 8765
MAX_ATTEMPTS = 10


def find_available_port(preferred: int, attempts: int = MAX_ATTEMPTS) -> int:
    for candidate in range(preferred, preferred + attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", candidate))
            except OSError:
                continue
            return candidate
    raise SystemExit(
        f"No free port in {preferred}-{preferred + attempts - 1}; pass a different --port."
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()

    port = find_available_port(args.port)
    if port != args.port:
        print(f"Port {args.port} is taken; using {port} instead.")
    handler = partial(http.server.SimpleHTTPRequestHandler, directory=REPO_ROOT)
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as server:
        print(f"Serving {REPO_ROOT} at http://127.0.0.1:{port}/ (Ctrl+C to stop)")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
