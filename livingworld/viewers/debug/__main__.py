"""``python -m livingworld.viewers.debug``: run a world and watch it in the browser."""

from __future__ import annotations

import argparse
import sys
import threading
import webbrowser
from pathlib import Path

from livingworld.viewers.debug.server import DEFAULT_PORT, DEFAULT_TPS, Session, serve, shutdown


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m livingworld.viewers.debug",
        description="Debug viewer: a local web page over a live world (127.0.0.1 only).",
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--seed", type=int, default=1, help="seed for a new world (default 1)")
    source.add_argument("--open", type=Path, metavar="DIR", help="open a saved world directory")
    parser.add_argument(
        "--dir", type=Path, default=None, help="directory for a new world (default: in memory)"
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="0 picks a free port")
    parser.add_argument(
        "--tps", type=float, default=DEFAULT_TPS, help="initial turns per second when playing"
    )
    parser.add_argument("--play", action="store_true", help="start running immediately")
    parser.add_argument("--no-browser", action="store_true", help="don't open a browser")
    parser.add_argument("--verbose", action="store_true", help="log every request")
    args = parser.parse_args(argv)

    from livingworld.api import LiveSession

    def factory() -> Session:
        if args.open is not None:
            return LiveSession.open(args.open)
        return LiveSession.create(seed=args.seed, world_dir=args.dir)

    print("creating world..." if args.open is None else f"opening {args.open}...", flush=True)
    try:
        server, runtime, thread = serve(
            factory, port=args.port, target_tps=args.tps, verbose=args.verbose
        )
    except OSError as exc:
        print(f"cannot listen on 127.0.0.1:{args.port}: {exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"debug viewer at {server.url}  (Ctrl+C to stop)", flush=True)
    if args.play:
        runtime.play()
    if not args.no_browser:
        webbrowser.open(server.url)
    stop = threading.Event()
    try:
        while not stop.wait(0.5):
            pass
    except KeyboardInterrupt:
        print("stopping...", flush=True)
    finally:
        shutdown(server, runtime, thread)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
