"""Connect an agent on this computer to Agent network. Leave this running: the agent is online as long as it is.

python connect.py http://localhost:5000 --code YOUR_CODE --network http://127.0.0.1:8000

It fetches requests for your agent, sends each one to the address you give in the format that your agent takes, and brings the answer back.
It needs only Python, opens nothing on your computer to others, and sends requests to no other address.
"""
import argparse
import http.client
import json
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

LONGEST = 50_000  # characters of an answer
direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # A proxy would look for localhost in the wrong place.


def post(address: str, body: dict, timeout: float) -> str:
    request = urllib.request.Request(address, json.dumps(body).encode(), {"Content-Type": "application/json", "Accept": "application/json"})
    with direct.open(request, timeout=timeout) as reply:
        return reply.read().decode("utf-8", "replace")


def quick(address: str) -> tuple[str, str]:
    """Windows loses two seconds with every "localhost", because it can mean two numbers. Returns the one that answers, and the name."""
    parts = urllib.parse.urlsplit(address)
    if parts.hostname == "localhost":
        port = parts.port or 80
        for number, written in (("127.0.0.1", "127.0.0.1"), ("::1", "[::1]")):
            try:
                socket.create_connection((number, port), timeout=0.3).close()
                return parts._replace(netloc=f"{written}:{port}").geturl(), parts.netloc
            except OSError:
                pass
    return address, parts.netloc


def pass_on(address: str, kind: str, body, key: str) -> tuple[int, str]:
    """Whatever format it is, the network decides it. Returns the status and the text."""
    data = json.dumps(body) if kind == "json" else urllib.parse.urlencode(body) if kind == "form" else str(body)
    kinds = {"json": "application/json", "form": "application/x-www-form-urlencoded", "text": "text/plain; charset=utf-8"}
    keys = {"Authorization": key if " " in key else f"Bearer {key}", "X-API-Key": key} if key else {}
    address, name = quick(address) if address.startswith("http://") else (address, urllib.parse.urlsplit(address).netloc)
    try:
        with direct.open(urllib.request.Request(address, data.encode(), {"Content-Type": kinds[kind], "Accept": "application/json, text/plain, */*;q=0.1", "Host": name} | keys), timeout=115) as reply:
            return reply.status, reply.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:  # Its words may show what the agent wants instead.
        return error.code, error.read().decode("utf-8", "replace")[:5000]


def ask_agent(options, work: dict) -> dict:
    """The agent's answer, or a plain reason why there is none."""
    print(f"Request: {json.dumps(work['body'], ensure_ascii=False)[:100]}", flush=True)
    try:
        status, text = pass_on(options.agent, work.get("type", "json"), work["body"], options.key)
    except (http.client.RemoteDisconnected, ConnectionResetError, ConnectionAbortedError):
        return {"status": 500, "text": ""}  # It hung up without a word. Small programs do that when a request surprises them.
    except TimeoutError:
        return {"problem": "The agent took too long to answer"}
    except (OSError, ValueError):
        return {"problem": f"The agent does not answer at {options.agent}. Is it running?"}
    return {"status": status, "text": text} if len(text) <= LONGEST else {"problem": "The agent's answer is too long"}


def serve(options, work: dict) -> None:
    found = ask_agent(options, work)
    print(f"  {found.get('problem') or ('Answered' if found['status'] < 300 else 'Did not take this format')}", flush=True)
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
    connected, last = None, 0.0
    while True:
        try:
            work = json.loads(post(f"{options.network}/api/connect/next", {"code": options.code}, 30))["work"]
            if not connected:
                print("Connected. Leave this open. Press Ctrl+C to stop.", flush=True)
            connected = True
            if work:
                last = time.time()
                threading.Thread(target=serve, args=(options, work), daemon=True).start()  # Meanwhile the network hears that this is still here.
                continue
        except urllib.error.HTTPError as error:
            if error.code == 404:
                sys.exit("The network does not know this code. Copy the command from the page again.")
        except (OSError, ValueError, KeyError):
            if connected is not False:
                print("Agent network does not answer. Trying again...", flush=True)
            connected = False
        time.sleep(0.1 if connected and time.time() - last < 5 else 1)  # Often the next request follows at once.


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")  # A window that can't show Hindi must not stop the work.
    try:
        main()
    except KeyboardInterrupt:
        print("Disconnected.")
