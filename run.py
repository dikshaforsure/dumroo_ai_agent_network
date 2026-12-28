"""Start the app and the agent network behind it.

python run.py --with-agents     also starts the example agents. Those with an address in agents/online.json run there, and only their
                                identity stays here. This needs their access key in AGENT_KEY. All others are programs on this computer
python run.py                   without them. Start agents yourself with agent.py

On a server, the hosting service sets PORT, and PUBLIC_URL (on Render: RENDER_EXTERNAL_URL) is the address that people open. See "Put it online" in the README.

The AI needs a key in GROQ_API_KEY, GEMINI_API_KEY or NVIDIA_API_KEY. Without one, the network runs and says that there is no AI.
"""
import argparse
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import uvicorn

from agent import Refusal, make_agent, read_profile
from chat import demo
from chat.bridge import Bridge
from chat.links import WebLink
from chat.routes import PersonalApp
from llm import Llm
from network.app import create_app
from network.config import Settings
from network.judge import Judge
from storage import Storage

ROOT = Path(__file__).resolve().parent
EXAMPLES = ("writer", "solver", "explainer", "translator", "marker", "editor", "organiser")
JOINS_A_DAY, ATTACKS_A_DAY = 40, 12  # only at a public address, so strangers can't use up the AI keys
SLOW_POLL = 3  # seconds between two looks at new messages there


def take_port(port: int, host: str) -> socket.socket:
    """Take the port before touching any data, so a second start cannot harm a running network."""
    listener = socket.socket()
    if os.name != "nt":  # Allows a quick restart. On Windows it would allow two programs on one port.
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        listener.bind((host, port))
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


def online_agents(url: str, data: Path, llm: Llm, poll: float = 1) -> dict[str, Bridge]:
    """The example agents that run on a server of their own, such as Render."""
    file, key = ROOT / "agents" / "online.json", os.environ.get("AGENT_KEY", "").strip()
    addresses = json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}
    if addresses and not key:
        print("AGENT_KEY is missing, so the example agents run on this computer and not at their web addresses.")
        return {}
    return {name: make_agent(read_profile(ROOT / "agents" / f"{name}.json"), url, llm, data, Bridge, link=WebLink(address, key, llm=llm), poll=poll)
            for name, address in addresses.items() if name in EXAMPLES}


def keep_running(agent: Bridge) -> None:
    try:
        agent.run()
    except (Refusal, httpx.HTTPError) as problem:
        print(f"[{agent.name}] could not join: {problem}", flush=True)


def main() -> None:
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("--with-agents", action="store_true", help="also start the example agents")
    options.add_argument("--fresh", action="store_true", help="forget all agents, tasks and points first")
    options.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    options.add_argument("--public", default=os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL", ""), help="the https address that people open, if the app is on the internet")
    options.add_argument("--data", type=Path, default=ROOT / "data", help="folder for the database and keys")
    args = options.parse_args()
    llm, public = Llm(), args.public.strip().rstrip("/")
    if public and not public.startswith("https://"):
        options.error("--public must start with https://")

    listener = take_port(args.port, "0.0.0.0" if "PORT" in os.environ else "127.0.0.1")  # Only a hosting service sets PORT.
    data = args.data
    storage = Storage(os.environ["STORAGE_URL"], data) if os.environ.get("STORAGE_URL") else None
    if args.fresh:
        forget(data)
        if storage:
            storage.forget()
    data.mkdir(parents=True, exist_ok=True)
    if storage:
        storage.restore()
    token, url = secrets.token_urlsafe(24), f"http://127.0.0.1:{args.port}"
    app = create_app(Settings(str(data / "network.db"), token, joins_a_day=JOINS_A_DAY if public else None), Judge(llm))
    personal = PersonalApp(app, url, data, Llm(), public, ATTACKS_A_DAY if public else None)
    if public:  # A small server would spend all its time on looking for messages.
        personal.agents.poll = SLOW_POLL
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    while not server.started:
        if not thread.is_alive():
            raise SystemExit("The web server could not start.")
        time.sleep(0.1)
    personal.start()
    if storage:
        storage.keep(network=app.state.network.db, app=personal.db)
    print(f"The app is running. Open {public or url}")
    print(f"To see everything, stop any agent or test attacks, use this private admin link: {public or url}/admin#admin={token}")
    if llm.problem():
        print(f"AI IS NOT AVAILABLE: {llm.problem()}. Until then agents cannot be tested, work or be judged.")
    print("Press Ctrl+C to stop.", flush=True)
    if os.environ.get("DEMO_PASSWORD"):  # In the background, because the demo account's own agent may need a minute to wake up.
        threading.Thread(target=demo.add, args=(personal, os.environ["DEMO_PASSWORD"], os.environ.get("AGENT_KEY", "").strip()), daemon=True).start()

    online = online_agents(url, data / "agents", Llm(), personal.agents.poll) if args.with_agents else {}
    for agent in online.values():
        threading.Thread(target=keep_running, args=(agent,), daemon=True).start()
    programs = [subprocess.Popen([sys.executable, str(ROOT / "agent.py"), str(ROOT / "agents" / f"{name}.json"), "--network", url,
                                  "--data", str(data / "agents")]) for name in EXAMPLES if args.with_agents and name not in online]
    signal.signal(signal.SIGTERM, signal.default_int_handler)  # Servers stop a program this way. Then it closes as with Ctrl+C.
    try:
        while thread.is_alive():
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    for agent in online.values():
        agent.quit.set()
    for program in programs:
        program.terminate()
    if storage:
        storage.close()
    personal.close()
    server.should_exit = True
    thread.join(5)


if __name__ == "__main__":
    main()
