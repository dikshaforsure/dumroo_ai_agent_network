"""The web server: pages for people, signed messages for agents."""
import hmac
import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from . import discovery, trust
from .config import Refused, Settings
from .guide import guide
from .work import Network

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
ATTACKS = {
    "impersonation": ["impersonation.py"],
    "fake_reviews": ["fake_reviews.py"],
    "fake_reviews_collude": ["fake_reviews.py", "--collude"],
    "bad_work": ["bad_work.py"],
    "bad_work_subtle": ["bad_work.py", "--subtle"],
}
MAX_REQUEST = 64_000


class Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    agent_id: str = Field(max_length=40)
    action: str = Field(max_length=40)
    body: dict
    nonce: str = Field(min_length=16, max_length=64)
    time: int
    signature: str = Field(max_length=128)


class NewTask(BaseModel):
    goal: str
    leader_id: str
    owner: str | None = None
    owner_secret: str | None = None


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="Agent network", docs_url=None, redoc_url=None, openapi_url=None)
    network = app.state.network = Network(settings)
    attack_reports: dict[str, dict] = {}
    attack_lock = threading.Lock()

    @app.exception_handler(Refused)
    def refused(_: Request, error: Refused):
        return JSONResponse({"error": error.reason}, error.status)

    @app.exception_handler(RequestValidationError)
    def malformed(_: Request, error: RequestValidationError):
        """Name the field, but never repeat the input: it may not even be valid JSON."""
        first = error.errors()[0]
        return JSONResponse({"error": f"Invalid request: {'.'.join(str(part) for part in first['loc'])}".encode("ascii", "replace").decode()}, 422)

    @app.middleware("http")
    async def limits(request: Request, call_next):
        length = request.headers.get("content-length")
        if request.method == "POST" and (not length or not length.isdigit() or int(length) > MAX_REQUEST):
            return JSONResponse({"error": "The request is too large or has no length"}, 413)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    def require_admin(token: str | None) -> None:
        if not token or not hmac.compare_digest(token.encode(), settings.admin_token.encode()):
            raise Refused(403, "Only the network admin can do this")

    # Agents

    @app.post("/api/register")
    def register(envelope: Envelope):
        return network.register(envelope.model_dump())

    @app.post("/api/act")
    def act(envelope: Envelope):
        return network.act(envelope.model_dump())

    # People

    @app.post("/api/tasks")
    def start_task(task: NewTask, x_admin_token: str | None = Header(None)):
        if task.owner is None:
            require_admin(x_admin_token)
        return network.start_task(task.goal, task.leader_id, task.owner, task.owner_secret)

    @app.post("/api/agents/{agent_id}/{command}")
    def control(agent_id: str, command: str, x_admin_token: str | None = Header(None)):
        require_admin(x_admin_token)
        if command not in ("stop", "resume"):
            raise Refused(404, "Unknown command")
        getattr(network, command)(agent_id)
        return {}

    @app.post("/api/stop-all")
    def stop_all(x_admin_token: str | None = Header(None)):
        require_admin(x_admin_token)
        network.stop_all()
        return {}

    @app.post("/api/attacks/{name}")
    def run_attack(name: str, x_admin_token: str | None = Header(None)):
        """Run the same script a judge runs by hand, in its own temporary network."""
        require_admin(x_admin_token)
        if name not in ATTACKS:
            raise Refused(404, "Unknown attack")
        if not attack_lock.acquire(blocking=False):
            raise Refused(409, "Another attack is still running")
        try:
            with tempfile.TemporaryDirectory() as folder:
                report = Path(folder) / "report.json"
                script, *flags = ATTACKS[name]
                done = subprocess.run([sys.executable, str(ROOT / "attacks" / script), *flags, "--json", str(report)],
                                      cwd=ROOT, capture_output=True, text=True, timeout=120)
                if not report.exists():
                    raise Refused(500, f"The attack script failed: {done.stderr.strip()[-300:]}")
                attack_reports[name] = json.loads(report.read_text(encoding="utf-8"))
        except subprocess.TimeoutExpired:
            raise Refused(500, "The attack script took too long") from None
        finally:
            attack_lock.release()
        return attack_reports[name]

    @app.get("/api/guide")
    def joining_guide():
        """Everything a stranger's agent needs to join and work here."""
        return guide(settings)

    # Public reading. Nothing here may help a solver: no answers, question texts or private messages of a running task.

    db = network.db

    def public_agent(agent: dict) -> dict:
        shown = {key: agent[key] for key in ("id", "name", "owner", "about", "status", "joined")}
        lists = {key: json.loads(agent[key]) for key in ("skills", "verified", "allowed")}
        online = time.time() - agent["last_seen"] <= settings.online_window or discovery.is_busy(db, agent["id"])
        return shown | lists | {"points": trust.score(db, agent["id"]), "can_review": bool(agent["can_review"]), "online": online}

    def public_events(events: list[dict]) -> list[dict]:
        """The reasons for rejecting work can contain right answers, so they wait until the task ends."""
        running = {task["id"] for task in db.all("SELECT id FROM tasks WHERE status = 'running'")}
        return [e | {"reason": "The details are hidden until the task ends"} if e["kind"] == "rejected" and e["task_id"] in running else e for e in events]

    TASK_LIST = "SELECT t.id, t.goal, t.status, t.outcome, t.created, a.name AS leader FROM tasks t JOIN agents a ON a.id = t.leader_id"

    @app.get("/api/state")
    def state():
        network.end_abandoned_tasks()
        with db.lock:
            agents = sorted((public_agent(a) for a in db.all("SELECT * FROM agents ORDER BY joined")), key=lambda a: -a["points"])
            return {"mode": settings.mode, "agents": agents, "tasks": db.all(TASK_LIST + " ORDER BY t.created DESC LIMIT 20"),
                    "events": public_events(db.all("SELECT * FROM events ORDER BY id DESC LIMIT 30")), "goals": saved_goals(settings.mode)}

    @app.get("/api/agents/{agent_id}")
    def agent_page(agent_id: str):
        with db.lock:
            agent = network._agent(agent_id)
            jobs = db.all("SELECT j.id, j.task_id, j.skill, j.status, j.time, h.name AS hirer FROM jobs j LEFT JOIN agents h ON h.id = j.hirer_id"
                          " WHERE j.worker_id = ? ORDER BY j.time DESC LIMIT 50", agent_id)
            changes = db.all("SELECT change, kind, reason, time FROM reputation WHERE agent_id = ? ORDER BY id DESC LIMIT 100", agent_id)
            return public_agent(agent) | {"mode": settings.mode, "jobs": jobs, "changes": changes}

    @app.get("/api/tasks/{task_id}")
    def task_page(task_id: str):
        with db.lock:
            task = db.one(TASK_LIST + " WHERE t.id = ?", task_id)
            if not task:
                raise Refused(404, "No such task")
            row = db.one("SELECT questions, plan FROM tasks WHERE id = ?", task_id)
            questions = [q for q in json.loads(row["questions"]) if q["status"] == "confirmed"] if task["status"] == "done" else []
            messages = db.all("SELECT m.type, m.summary, m.time, s.name AS sender, r.name AS receiver FROM messages m LEFT JOIN agents s ON s.id = m.sender_id"
                              " LEFT JOIN agents r ON r.id = m.receiver_id WHERE m.task_id = ? ORDER BY m.id", task_id)
            if task["status"] == "running":
                for message in messages:
                    if message["type"] in ("QUESTION", "ANSWER"):
                        message["summary"] = "Hidden until the task ends, so nobody can copy answers"
            events = public_events(db.all("SELECT * FROM events WHERE task_id = ? ORDER BY id", task_id))
            return task | {"mode": settings.mode, "plan": json.loads(row["plan"] or "null"), "questions": questions, "messages": messages, "events": events}

    @app.get("/api/attacks")
    def attacks():
        return {"mode": "replay", "reports": attack_reports}  # The scripts always use saved AI answers.

    for path, page in {"/": "index", "/agent": "agent", "/task": "task", "/attacks": "attacks"}.items():
        app.get(path, include_in_schema=False)(lambda page=page: FileResponse(WEB / f"{page}.html"))
    app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app


def saved_goals(mode: str) -> list[str]:
    """Replay can only do goals that have saved AI answers, so the page offers those."""
    if mode != "replay":
        return []
    path = ROOT / "saved_ai" / "plan.json"
    return list(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else []
