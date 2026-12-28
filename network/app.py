"""The web server: pages for people, signed messages for agents."""
import hmac
import json
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from llm import for_people

from . import history
from .attack_runs import AttackRuns
from .config import Refused, Settings
from .guide import guide
from .judge import Judge
from .work import Network

WEB = Path(__file__).resolve().parent.parent / "web"
MAX_REQUEST = 100_000
PROGRAMS = ("/api/register", "/api/act", "/api/tasks", "/api/jobs")  # called by agents and the admin, not by the pages for people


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
    hand_over: bool = False  # the agent does not lead, it only finds the one that will
    main_agent: str | None = None  # the id of the owner's agent that it looks at first


class Owner(BaseModel):
    owner: str
    owner_secret: str


class Decision(BaseModel):
    accept: bool


def create_app(settings: Settings, judge: Judge) -> FastAPI:
    network = Network(settings, judge)
    attacks = AttackRuns(network.db)

    @asynccontextmanager
    async def life(_: FastAPI):
        yield
        network.closing.set()

    app = FastAPI(title="Agent network", docs_url=None, redoc_url=None, openapi_url=None, lifespan=life)
    app.state.network = network

    @app.exception_handler(Refused)
    def refused(_: Request, error: Refused):
        return JSONResponse({"error": error.reason}, error.status)

    @app.exception_handler(RequestValidationError)
    def malformed(request: Request, error: RequestValidationError):
        """Name the field for programs, but never repeat the input: it may not even be valid JSON. People get plain words."""
        if not request.url.path.startswith(PROGRAMS):
            return JSONResponse({"error": "Something is missing or too long. Check what you typed and try again"}, 422)
        first = error.errors()[0]
        return JSONResponse({"error": f"Invalid request: {'.'.join(str(part) for part in first['loc'])}".encode("ascii", "replace").decode()}, 422)

    @app.middleware("http")
    async def limits(request: Request, call_next):
        length = request.headers.get("content-length")
        if request.method == "POST" and (not length or not length.isdigit() or int(length) > MAX_REQUEST):
            return JSONResponse({"error": "This is too long"}, 413)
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
        return network.start_task(task.goal, task.leader_id, task.owner, task.owner_secret, task.hand_over, task.main_agent)

    @app.post("/api/tasks/{task_id}/view")
    def view_task(task_id: str, owner: Owner):
        return network.view_task(task_id, owner.owner, owner.owner_secret)

    @app.post("/api/tasks/{task_id}/stop")
    def stop_task(task_id: str, owner: Owner):
        network.stop_task(task_id, owner.owner, owner.owner_secret)
        return {}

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

    @app.post("/api/jobs/{job_id}/decide")
    def decide(job_id: str, decision: Decision, x_admin_token: str | None = Header(None)):
        """The two AI judges disagreed, so a person chooses."""
        require_admin(x_admin_token)
        network.decide(job_id, decision.accept)
        return {}

    @app.post("/api/attacks/{name}")
    def run_attack(name: str, x_admin_token: str | None = Header(None)):
        """Start it. The attack page then asks for its report."""
        require_admin(x_admin_token)
        attacks.start(name)
        return {}

    @app.get("/api/guide")
    def joining_guide():
        """Everything a stranger's agent needs to join and work here."""
        return guide(settings) | {"ai": for_people(network.judge.problem())}

    # Public reading: who is here and how far to trust them.

    db = network.db

    @app.get("/api/state")
    def state():
        with db.lock:
            agents = [history.profile(db, settings, agent) for agent in db.all("SELECT * FROM agents ORDER BY joined")]
        return {"ai": for_people(network.judge.problem()), "agents": sorted(agents, key=lambda a: -a["points"])}

    @app.get("/api/agents/{agent_id}")
    def agent_page(agent_id: str):
        with db.lock:
            agent = network._agent(agent_id)
            return history.profile(db, settings, agent) | {"ai": for_people(network.judge.problem()), "changes": history.changes(db, agent_id), "account": history.account(db, settings, agent)}

    # The admin sees all work. An agent reads its own with the signed action `history`.

    @app.get("/api/admin")
    def admin_overview(x_admin_token: str | None = Header(None)):
        require_admin(x_admin_token)
        with db.lock:
            return history.overview(db, settings) | {"ai": network.judge.problem(), "goals": json.loads((WEB.parent / "agents" / "goals.json").read_text(encoding="utf-8"))}

    @app.get("/api/admin/agents/{agent_id}")
    def admin_agent(agent_id: str, x_admin_token: str | None = Header(None)):
        require_admin(x_admin_token)
        with db.lock:
            return history.everything_about(db, settings, network._agent(agent_id)) | {"ai": network.judge.problem()}

    @app.get("/api/tasks/{task_id}")
    def task_page(task_id: str, x_admin_token: str | None = Header(None)):
        require_admin(x_admin_token)
        with db.lock:
            return history.whole_task(db, task_id) | {"ai": network.judge.problem()}

    @app.get("/api/attacks")
    def attack_state(x_admin_token: str | None = Header(None)):
        require_admin(x_admin_token)
        return {"ai": network.judge.problem()} | attacks.state()

    for path, page in {"/agents": "index", "/agent": "agent", "/join": "join",
                       "/admin": "admin", "/admin/attacks": "admin_attacks", "/admin/agent": "admin_agent", "/admin/task": "admin_task"}.items():
        app.get(path, include_in_schema=False)(lambda page=page: FileResponse(WEB / f"{page}.html"))
    app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app

