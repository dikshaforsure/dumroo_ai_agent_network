"""Start the network and its three agents.

python run.py            replay mode: saved AI answers, no key needed
python run.py --live     real AI through Groq, needs GROQ_API_KEY
"""
import argparse
import os
import secrets
import shutil
import socket
import threading
import time
from pathlib import Path

import uvicorn

from agents.ai import Ai
from agents.start import PROFILES, make_agent, read_profile, start
from network.app import create_app
from network.config import REPLAY_SEED, Settings

DATA = Path(__file__).resolve().parent / "data"


def take_port(port: int) -> socket.socket:
    """Take the port before touching any data, so a second start cannot harm a running network."""
    listener = socket.socket()
    if os.name != "nt":  # Allows a quick restart. On Windows it would allow two programs on one port.
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        listener.bind(("127.0.0.1", port))
        listener.listen()
    except (OSError, OverflowError):
        raise SystemExit(f"Could not start on port {port}. Is it already in use? Stop the other program or choose another --port.") from None
    return listener


def forget(data: Path) -> None:
    """Delete the history first. If another network is still using it, stop before the keys are gone."""
    try:
        for name in ("live.db", "replay.db"):
            (data / name).unlink(missing_ok=True)
    except PermissionError:
        raise SystemExit(f"Another network is still using {data}. Stop it first.") from None
    for name in ("keys", "owners"):
        shutil.rmtree(data / name, ignore_errors=True)


def main() -> None:
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("--live", action="store_true", help="use Groq")
    options.add_argument("--replay", action="store_true", help="use saved answers (the default)")
    options.add_argument("--fresh", action="store_true", help="forget all agents, tasks and points first")
    options.add_argument("--port", type=int, default=8000)
    options.add_argument("--data", type=Path, default=DATA, help="folder for the database and keys")
    options.add_argument("--pace", type=float, default=2, help="seconds each replayed AI answer takes")
    args = options.parse_args()
    if args.live and args.replay:
        options.error("choose --live or --replay, not both")
    mode = "live" if args.live else "replay"
    ai = Ai(args.live, pace=args.pace)

    listener = take_port(args.port)
    if args.fresh:
        forget(args.data)
    args.data.mkdir(parents=True, exist_ok=True)

    token = secrets.token_urlsafe(24)
    # Replay uses a fixed set of test questions. Live makes new ones every time.
    seed = None if args.live else REPLAY_SEED
    app = create_app(Settings(str(args.data / f"{mode}.db"), token, mode, test_seed=seed))
    url = f"http://127.0.0.1:{args.port}"
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    while not server.started:
        if not thread.is_alive():
            raise SystemExit("The web server could not start.")
        time.sleep(0.1)

    agents = [make_agent(read_profile(path), url, ai, args.data) for path in sorted(PROFILES.glob("*.json"))]
    for agent in agents:
        start(agent)
    print(f"Agent network is running in {mode.upper()} mode.")
    print(f"Open this private admin link: {url}/#admin={token}")
    print("Press Ctrl+C to stop. The agents are taking their entry tests.")
    told = False
    try:
        while thread.is_alive():
            if not told and all(agent.ready.is_set() for agent in agents):
                print("All agents are ready for a task.")
                told = True
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    for agent in agents:
        agent.quit.set()
    server.should_exit = True
    thread.join(5)


if __name__ == "__main__":
    main()
