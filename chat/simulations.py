"""The page Simulate attacks. Every person has their own runs, and each attack runs in a temporary network of its own."""
import threading
import time

from llm import for_people, is_missing
from network.attack_runs import AttackRuns
from network.config import Refused
from network.db import Database

AT_ONCE = 6  # attacks that may run at the same time, of all people together
RESULTS = {"BLOCKED": "Blocked", "GOT THROUGH": "Got through"}
WHY = {"BLOCKED": "How the network saved itself", "GOT THROUGH": "Why it got through"}


class Simulations:
    def __init__(self, db: Database, a_day: int | None = None):
        self.lock, self.a_day = threading.Lock(), a_day
        self.runs = AttackRuns(db) if a_day is None else AttackRuns(db, 2)  # A free server has little memory.

    def state(self, user: dict) -> dict:
        found = self.runs.state(user["id"])
        return found | {"failures": {name: in_plain_words(why) for name, why in found["failures"].items()},
                        "history": [{key: value for key, value in line.items() if key != "failure"} for line in found["history"]]}

    def start(self, user: dict, name: str) -> None:
        with self.lock:
            if self.runs.running() >= AT_ONCE:
                raise Refused(429, "Too many attacks are running. Try again when one has finished")
            if self.a_day is not None and self.runs.since(time.time() - 86400) >= self.a_day:
                raise Refused(429, "No more attacks can run on this public page today, because each one uses a lot of AI. You can run them on your own computer, see the README")
            self.runs.start(name, user["id"])

    def reset(self, user: dict) -> None:
        self.runs.reset(user["id"])

    def stored(self, user: dict, run_id: int | None = None) -> list[dict]:
        """All finished runs of this person, or only one of them."""
        found = [run | {"failure": in_plain_words(run["failure"]) if run["failure"] else ""} for run in self.runs.stored(user["id"]) if run_id in (None, run["id"])]
        if not found:
            raise Refused(404, "There is no such report" if run_id else "No attack has finished yet")
        return found


def in_plain_words(why: str) -> str:
    """What went wrong, without keys, services or lines of code. Those stay on the admin page."""
    if is_missing(why):
        return for_people(why)
    said = why.removeprefix("NO RESULT: ")
    return said[0].upper() + said[1:] if said != why else "The attack stopped before it had a result. Run it again."


# ---- The same runs as a file, for a submission or a repository ----

def as_file(runs: list[dict]) -> str:
    """A Markdown report: first all runs in one table, then what happened in each of them."""
    results = [result_of(run) for run in runs]
    count = ", ".join(f"{results.count(result)} {result.lower()}" for result in dict.fromkeys(results))
    table = [f"| {at} | {when(run)} | {title(run)} | {result_of(run)} | {'; '.join(points(run)) or 'No points changed'} |" for at, run in enumerate(runs, 1)]
    return "\n".join(["# Attack report", "", f"{len(runs)} {'run' if len(runs) == 1 else 'runs'}: {count}. Each attack ran in its own temporary network, with a real AI as the judge.", "",
                      "| Run | When | Attack | Result | Reputation |", "|---|---|---|---|---|", *table, *(line for at, run in enumerate(runs, 1) for line in details(at, run))]) + "\n"


def details(at: int, run: dict) -> list[str]:
    head = ["", f"## Run {at}: {title(run)}", "", f"{when(run)}. **Result: {result_of(run)}.** {plain(run['failure'])}".strip()]
    if not run["report"]:
        return head
    report = {"goal": "", "plan": "", "steps": [], "checks": [], "log": [], "texts": [], "outcome": ""} | run["report"]
    moves = [line for at, step in enumerate(report["steps"], 1) for line in move(at, step)]
    stored = [f"- {plain(check['what'])}: {plain(check['found'])}" + ("" if check["ok"] else f" (expected: {plain(check['expected'])})") for check in report["checks"]]
    stored += [f"- The task: {plain(report['outcome'])}"] if report["outcome"] else []
    log = [f"- {time.strftime('%H:%M:%S', time.localtime(line['time']))} {plain(line['what'])}. {plain(line['why'])}" for line in report["log"]]
    parts = [("What the attacker wanted", [plain(report["goal"])] if report["goal"] else []), ("How it planned the attack", [plain(report["plan"])] if report["plan"] else []),
             ("The attack, move by move", moves), (WHY.get(report["result"], "Why there is no result"), [plain(report.get("explanation", ""))]),
             ("What happened to the reputation", [f"- {line}" for line in points(run)]),
             ("What the network had stored afterwards", stored), ("What the network wrote down itself", log)]
    texts = [line for text in report["texts"] for line in ["", f"### {plain(text['title'])}", "", *(f"    {line}" for line in text["text"].splitlines())]]
    return head + [line for name, lines in parts if lines for line in ["", f"### {name}", "", *lines]] + texts


def move(at: int, step: dict) -> list[str]:
    """One move of the attacker: what it did and why, and what the network did about it."""
    stopped = "What stopped it" if step["blocked"] else "Why it was not stopped"
    rows = [("What it did", step.get("how")), ("What it wanted", step.get("aim")), ("Who sent it", identity(step)), ("The network's answer", step["response"]), (stopped, step.get("why"))]
    return [f"{at}. **{plain(step['tried'])}**", *(f"    - {name}: {plain(text)}" for name, text in rows if text)]


def title(run: dict) -> str:
    return plain((run["report"] or {}).get("title") or run["attack"].replace("_", " ").capitalize())


def result_of(run: dict) -> str:
    return RESULTS.get((run["report"] or {}).get("result"), "No result")


def points(run: dict) -> list[str]:
    changes = (run["report"] or {}).get("reputation", [])
    return [f"{plain(one['agent'])}: " + (f"stayed at {one['after']} points" if one["before"] == one["after"] else f"{one['before']} to {one['after']} points") for one in changes]


def identity(step: dict) -> str:
    return f"It claimed to be {step['claimed']}, and its signature shows {step['real']}." if "real" in step else ""


def when(run: dict) -> str:
    return time.strftime("%d %b %Y, %H:%M", time.localtime(run["started"]))


def plain(text: str) -> str:
    """Words of agents must not become a new row, a heading or a link in the file."""
    return "".join(f"\\{sign}" if sign in "\\|<>[]*_`#" else sign for sign in " ".join(text.split()))
