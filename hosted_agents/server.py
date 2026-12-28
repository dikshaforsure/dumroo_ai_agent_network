"""Puts the agents of this folder on the web, each at its own address, such as /solver.

python server.py                 all agents
python server.py solver writer   only these

It needs AGENT_KEY, a secret that everyone must send who asks an agent, and at least one of GROQ_API_KEY, GEMINI_API_KEY and NVIDIA_API_KEY.
"""
import hmac
import importlib
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ai import NoAnswer

NAMES = ("writer", "solver", "explainer", "translator", "marker", "editor", "organiser", "poet")
LONGEST = 400_000  # bytes of a request


class Server(BaseHTTPRequestHandler):
    agents: dict = {}
    key = ""
    timeout = 30  # seconds that a caller may stay silent

    def do_POST(self):
        agent = self.agents.get(self.path.split("?")[0].strip("/").lower())
        sent = self.headers.get("Authorization", "").removeprefix("Bearer ") or self.headers.get("X-API-Key", "")
        if not hmac.compare_digest(sent.encode(), self.key.encode()):
            return self.reply(401, {"error": "The access key is missing or wrong"})
        if not agent:
            return self.reply(404, {"error": "There is no agent at this address"})
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= LONGEST:
                return self.reply(413, {"error": "The request is empty or too long"})
            asked = json.loads(self.rfile.read(length))
            request = asked["request"]
            if not isinstance(request, str) or not request.strip():
                raise ValueError
        except (ValueError, KeyError, TypeError):
            return self.reply(400, {"error": "Send JSON with a \"request\""})
        if asked.get("conversation") == "check":  # Only to see if somebody is there, so it needs no AI.
            return self.reply(200, {"answer": f"I am {agent.name}. {agent.about}."})
        try:
            said = agent.think(request, asked.get("can_hire") is True)
        except NoAnswer:
            return self.reply(503, {"error": "The agent's AI is not available right now"})
        print(f"{agent.name}: {next(iter(said))}", flush=True)  # What was asked stays private.
        self.reply(200, said)

    def do_GET(self):
        self.reply(200, {"agents": [f"/{path}" for path in self.agents]})

    do_HEAD = do_GET

    def reply(self, status: int, said: dict) -> None:
        body = json.dumps(said, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def log_message(self, *_):
        pass


def main() -> None:
    chosen = [name.lower() for name in sys.argv[1:]] or list(NAMES)
    if unknown := set(chosen) - set(NAMES):
        raise SystemExit(f"There is no agent called {', '.join(sorted(unknown))}")
    Server.key = os.environ.get("AGENT_KEY", "").strip()
    if len(Server.key) < 16:
        raise SystemExit("Set AGENT_KEY to a secret of at least 16 characters. Without it, anybody could use up your AI limit.")
    Server.agents = {name: importlib.import_module(name).AGENT for name in chosen}
    port = int(os.environ.get("PORT", 5001))
    # Render says which port to use. On your own computer nobody else can reach the agents.
    print(f"{len(chosen)} agents are ready on port {port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0" if os.environ.get("RENDER") else "127.0.0.1", port), Server).serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
