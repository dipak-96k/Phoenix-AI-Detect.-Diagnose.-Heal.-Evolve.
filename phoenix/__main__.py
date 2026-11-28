import argparse
import os
import sys
import threading
from pathlib import Path

import uvicorn

from .core import Home


def main():
    parser = argparse.ArgumentParser(description="Phoenix local payment demo")
    parser.add_argument("command", choices=["run", "key", "_demo"], nargs="?", default="run")
    state_root = (
        os.environ.get("LOCALAPPDATA")
        or os.environ.get("XDG_STATE_HOME")
        or Path.home() / ".local/state"
    )
    parser.add_argument("directory", nargs="?", default=str(Path(state_root) / "PhoenixAI"))
    parser.add_argument("--role", choices=["viewer", "operator", "approver"], default="approver")
    args = parser.parse_args()
    home = Home(Path(args.directory).resolve())
    if args.command == "_demo":
        from .demo import create_demo

        app, port = create_demo(home, os.environ.pop("PHOENIX_CHILD_KEY")), 8001
    else:
        home.setup()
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
