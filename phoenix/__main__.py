import argparse
import os
import sys
import threading
from pathlib import Path

import uvicorn

from .core import ERROR_RATE, MIN_REQUESTS, DetectionPolicy, Home, default_state_directory


def main():
    parser = argparse.ArgumentParser(description="Phoenix local payment demo")
    parser.add_argument("command", choices=["run", "key", "_demo"], nargs="?", default="run")
    parser.add_argument("directory", nargs="?", default=str(default_state_directory()))
    parser.add_argument("--role", choices=["viewer", "operator", "approver"], default="approver")
    parser.add_argument(
        "--min-requests", type=int, help="First run only, requests per detection window"
    )
    parser.add_argument(
        "--error-rate", type=float, help="First run only, 5xx fraction for detection"
    )
    args = parser.parse_args()
    policy = None
    if args.min_requests is not None or args.error_rate is not None:
        if args.command != "run":
            parser.error("Detector settings apply only to the run command")
        try:
            policy = DetectionPolicy(
                MIN_REQUESTS if args.min_requests is None else args.min_requests,
                ERROR_RATE if args.error_rate is None else args.error_rate,
            )
        except ValueError as exc:
            parser.error(str(exc))
    home = Home(Path(args.directory).resolve())
    if args.command == "_demo":
        from .demo import create_demo

        app, port = create_demo(home, os.environ.pop("PHOENIX_CHILD_KEY")), 8001
    else:
        try:
            home.setup(policy)
        except ValueError as exc:
            parser.error(str(exc))
        if args.command == "key":
            print(home.login_key(args.role))
            return
        from .web import create_app

        app, port = create_app(home), 8000
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, access_log=False, log_level="warning")
    )
    if args.command == "_demo":

        def watch_parent():
            # The write end exists only in the owning controller. EOF also covers a controller crash.
            sys.stdin.buffer.read(1)
            server.should_exit = True

        threading.Thread(target=watch_parent, daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
