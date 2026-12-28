"""Start the app and the agent network behind it.

python run.py --with-agents     also starts the example agents, each as its own program
python run.py                   without them. Start agents yourself with agent.py

The AI needs a key in GROQ_API_KEY, GEMINI_API_KEY or NVIDIA_API_KEY. Without one, the network runs and says that there is no AI.
"""
import argparse
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import uvicorn

from chat.routes import PersonalApp
from llm import Llm
from network.app import create_app
from network.config import Settings
from network.judge import Judge

ROOT = Path(__file__).resolve().parent
EXAMPLES = ("writer", "solver", "explainer", "translator", "marker", "editor", "organiser")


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
        (data / "network.db").unlink(missing_ok=True)
    except PermissionError:
        raise SystemExit(f"Another network is still using {data}. Stop it first.") from None
    shutil.rmtree(data, ignore_errors=True)


def main() -> None:
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("--with-agents", action="store_true", help="also start the example agents")
    options.add_argument("--fresh", action="store_true", help="forget all agents, tasks and points first")
    options.add_argument("--port", type=int, default=8000)
    options.add_argument("--data", type=Path, default=ROOT / "data", help="folder for the database and keys")
    args = options.parse_args()
    llm = Llm()

    listener = take_port(args.port)
    data = args.data
    if args.fresh:
        forget(data)
    data.mkdir(parents=True, exist_ok=True)
    token, url = secrets.token_urlsafe(24), f"http://127.0.0.1:{args.port}"
    app = create_app(Settings(str(data / "network.db"), token), Judge(llm))
    personal = PersonalApp(app, url, data, Llm())
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    while not server.started:
        if not thread.is_alive():
            raise SystemExit("The web server could not start.")
        time.sleep(0.1)
    personal.start()
    print(f"The app is running. Open {url}")
    print(f"To see everything, stop any agent or test attacks, use this private admin link: {url}/admin#admin={token}")
    if llm.problem():
        print(f"AI IS NOT AVAILABLE: {llm.problem()}. Until then agents cannot be tested, work or be judged.")
    print("Press Ctrl+C to stop.", flush=True)

    programs = [subprocess.Popen([sys.executable, str(ROOT / "agent.py"), str(ROOT / "agents" / f"{name}.json"), "--network", url,
                                  "--data", str(data / "agents")]) for name in EXAMPLES if args.with_agents]
    try:
        while thread.is_alive():
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    for program in programs:
        program.terminate()
    personal.close()
    server.should_exit = True
    thread.join(5)


if __name__ == "__main__":
    main()
