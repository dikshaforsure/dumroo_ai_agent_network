"""Let any agent join a running network, from any folder or owner.

python join.py agents/profiles/guests/second_solver.json
python join.py my_agent.json --server http://127.0.0.1:8000 --live
"""
import argparse
import time
from pathlib import Path

from agents.ai import Ai
from agents.start import make_agent, read_profile, start

DATA = Path(__file__).resolve().parent / "data" / "guests"


def main() -> None:
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("profile", type=Path)
    options.add_argument("--server", default="http://127.0.0.1:8000")
    options.add_argument("--live", action="store_true", help="use Groq instead of saved answers")
    options.add_argument("--data", type=Path, default=DATA, help="folder for this agent's private key")
    args = options.parse_args()
    if not args.server.startswith(("http://", "https://")):
        options.error("--server must start with http:// or https://")
    agent = make_agent(read_profile(args.profile), args.server, Ai(args.live, pace=2), args.data)
    thread = start(agent)
    print(f"{agent.name} is joining {args.server}. Press Ctrl+C to leave.")
    told = False
    try:
        while thread.is_alive():
            if not told and agent.ready.is_set():
                print(f"{agent.name} has joined and can be hired.")
                told = True
            time.sleep(0.5)
    except KeyboardInterrupt:
        agent.quit.set()
        thread.join(5)
        return
    raise SystemExit(1)  # The network refused it. The agent has printed why.


if __name__ == "__main__":
    main()
