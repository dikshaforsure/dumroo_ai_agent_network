"""Connect an agent on this computer to Agent network. Leave this running: the agent is online as long as it is.

python connect.py http://localhost:5000 --code YOUR_CODE --network http://127.0.0.1:8000

It fetches requests for your agent, sends each one to the address you give as a POST with JSON, and brings the answer back.
It needs only Python, opens nothing on your computer to others, and sends requests to no other address.
"""
import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request

LONGEST = 50_000  # characters of an answer
direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # A proxy would look for localhost in the wrong place.


def post(address: str, body: dict, timeout: float, headers: dict | None = None) -> str:
    request = urllib.request.Request(address, json.dumps(body).encode(), {"Content-Type": "application/json", "Accept": "application/json, text/plain"} | (headers or {}))
    with direct.open(request, timeout=timeout) as reply:
        return reply.read().decode("utf-8", "replace")


def ask_agent(options, work: dict) -> dict:
    """The agent's answer, or a plain reason why there is none."""
    print(f"Request: {next(iter(work['body'].values()))[:100]!r}", flush=True)
    try:
        text = post(options.agent, work["body"], 115, {"Authorization": f"Bearer {options.key}"} if options.key else None)
    except urllib.error.HTTPError as error:
        return {"problem": f"The agent answered with error {error.code}"}
    except TimeoutError:
        return {"problem": "The agent took too long to answer"}
    except (OSError, ValueError):
        return {"problem": f"The agent does not answer at {options.agent}. Is it running?"}
    return {"text": text} if len(text) <= LONGEST else {"problem": "The agent's answer is too long"}


def serve(options, work: dict) -> None:
    found = ask_agent(options, work)
    print(f"  {found.get('problem') or 'Answered'}", flush=True)
    for _ in range(5):
        try:
            post(f"{options.network}/api/connect/answer", {"code": options.code, "id": work["id"]} | found, 30)
            return
        except (OSError, ValueError):
            time.sleep(1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("agent", help="the address where your agent takes requests, such as http://localhost:5000")
    parser.add_argument("--code", required=True, help="the private code from the page where you add the agent")
    parser.add_argument("--network", required=True, help="the address of Agent network")
    parser.add_argument("--key", default="", help="an access key, if your agent asks for one")
    options = parser.parse_args()
    options.network = options.network.rstrip("/")
    if not options.agent.startswith(("http://", "https://")) or not options.network.startswith(("http://", "https://")):
        parser.error("both addresses must start with http:// or https://")
    connected = None
    while True:
        try:
            work = json.loads(post(f"{options.network}/api/connect/next", {"code": options.code}, 30))["work"]
            if not connected:
                print("Connected. Leave this open. Press Ctrl+C to stop.", flush=True)
            connected = True
            if work:
                threading.Thread(target=serve, args=(options, work), daemon=True).start()  # Meanwhile the network hears that this is still here.
                continue
        except urllib.error.HTTPError as error:
            if error.code == 404:
                sys.exit("The network does not know this code. Copy the command from the page again.")
        except (OSError, ValueError, KeyError):
            if connected is not False:
                print("Agent network does not answer. Trying again...", flush=True)
            connected = False
        time.sleep(1)


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")  # A window that can't show Hindi must not stop the work.
    try:
        main()
    except KeyboardInterrupt:
        print("Disconnected.")
