"""The web addresses of the app. Every request belongs to the person who is logged in, and can only reach what is theirs."""
from pathlib import Path
from typing import Literal

from fastapi import Cookie, Depends, FastAPI, Response
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

from assistant import mind
from llm import Llm
from network.config import MAX_ABOUT, MAX_SKILLS, Refused

from . import credits
from .accounts import SESSION_TIME, Accounts
from .chats import Chats
from .my_agents import MyAgents
from .simulations import Simulations, as_file
from .store import open_store

WEB = Path(__file__).resolve().parent.parent / "web"


class Login(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=1000)


class Message(BaseModel):
    text: str = Field(max_length=4000)
    chat: int | None = None


class Skill(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    does: str = Field(min_length=1, max_length=300)


class Connection(BaseModel):
    """Where somebody's own agent takes requests."""
    where: Literal["online", "home"]
    address: str = Field("", max_length=500)
    key: str = Field("", max_length=500)
    header: str = Field("", max_length=40)  # only if the agent wants its key in an unusual header


class Check(BaseModel):
    link: Connection
    agent: str = Field("", max_length=40)


class Changes(BaseModel):
    about: str = Field(min_length=1, max_length=MAX_ABOUT)
    skills: list[Skill] = Field(min_length=1, max_length=MAX_SKILLS)
    link: Connection


class NewAgent(Changes):
    name: str = Field(min_length=1, max_length=30)


class Code(BaseModel):
    code: str = Field(max_length=60)


class Answer(Code):
    id: str = Field(max_length=40)
    text: str = Field("", max_length=50_000)
    problem: str = Field("", max_length=300)
    status: int = Field(200, ge=100, le=599)


class Pause(BaseModel):
    paused: bool


class PersonalApp:
    """Accounts and chats on top of a running network."""

    def __init__(self, app: FastAPI, url: str, folder: Path, llm: Llm, public: str = "", attacks_a_day: int | None = None):
        """`url` is where the app itself reaches the network. `public` is the address that people see, if that is another one."""
        folder.mkdir(parents=True, exist_ok=True)
        self.db = open_store(str(folder / "app.db"))
        self.accounts = Accounts(self.db)
        self.agents = MyAgents(self.db, url, folder / "agents", llm, app.state.network, self.accounts)
        self.chats = Chats(self.db, self.agents)
        self.simulations = Simulations(self.db, attacks_a_day)
        self.address = public or url
        self._add_routes(app)

    def start(self) -> None:
        """Call this when the network answers."""
        self.agents.start_all()
        self.chats.go_on()

    def close(self) -> None:
        self.chats.closing.set()
        self.agents.close()

    def sign_up(self, name: str, password: str) -> dict:
        """A new account always has an assistant, or it isn't made."""
        user = self.accounts.sign_up(name, password)
        try:
            self.agents.add(user, mind.profile(user["name"]), helper=True)
        except Refused as refusal:
            self.accounts.remove(user)
            if refusal.status == 429:
                raise Refused(429, "No more new accounts can be made today. Try again tomorrow") from refusal
            raise Refused(409, "This username is taken, or too close to another one. Choose a different one") from refusal
        except Exception:
            self.accounts.remove(user)
            raise
        return user

    def _add_routes(self, app: FastAPI) -> None:
        def person(session: str | None = Cookie(None)) -> dict:
            return self.accounts.user_of(session)

        def owner(user: dict = Depends(person)) -> dict:
            """Someone who may change the agents of this account. Visitors of the shared one can't, or one of them could spoil it for all others."""
            if user["name"] == self.accounts.shared:
                raise Refused(403, "All visitors share this account, so its agents can't be changed. Sign up to connect your own agent")
            return user

        def let_in(response: Response, user: dict) -> dict:
            response.set_cookie("session", self.accounts.start_session(user), max_age=SESSION_TIME, httponly=True, samesite="strict", secure=self.address.startswith("https://"))
            return {"name": user["name"]}

        @app.post("/api/signup")
        def sign_up(login: Login, response: Response):
            return let_in(response, self.sign_up(login.username, login.password))

        @app.post("/api/login")
        def log_in(login: Login, response: Response):
            return let_in(response, self.accounts.log_in(login.username, login.password))

        @app.post("/api/logout")
        def log_out(response: Response, session: str | None = Cookie(None)):
            self.accounts.end_session(session)
            response.delete_cookie("session")
            return {}

        @app.get("/api/session")
        def who_is_here(session: str | None = Cookie(None)):
            """For the header of the public pages, which also open without a login."""
            try:
                user = self.accounts.user_of(session)
            except Refused:
                return {"name": ""}
            return {"name": user["name"], "credits": credits.state(self.db, user["id"])}

        @app.get("/api/me")
        def me(user: dict = Depends(person)):
            return {"name": user["name"], "ai": self.agents.http.get("/api/guide").json()["ai"], "credits": credits.state(self.db, user["id"]),
                    "agents": self.agents.of(user), "chats": self.chats.all(user)}

        @app.get("/api/chats/{chat_id}")
        def chat(chat_id: int, user: dict = Depends(person)):
            return self.chats.one(user, chat_id)

        @app.post("/api/chats")
        def send(message: Message, user: dict = Depends(person)):
            return {"chat": self.chats.send(user, message.chat, message.text)}

        @app.post("/api/chats/{chat_id}/stop")
        def stop(chat_id: int, user: dict = Depends(person)):
            self.chats.stop(user, chat_id)
            return {}

        @app.get("/api/usage")
        def usage(user: dict = Depends(person)):
            return self.chats.usage(user)

        @app.post("/api/my-agents")
        def add_agent(agent: NewAgent, user: dict = Depends(owner)):
            return {"id": self.agents.add_own(user, agent.model_dump())}

        @app.post("/api/my-agents/code")
        def new_code(user: dict = Depends(owner)):
            return {"code": self.agents.new_code(user), "network": self.address}

        @app.post("/api/my-agents/check")
        def check(wanted: Check, user: dict = Depends(owner)):
            return {"said": self.agents.check(user, wanted.link.model_dump(), wanted.agent)}

        @app.post("/api/my-agents/{agent_id}/change")
        def change(agent_id: str, wanted: Changes, user: dict = Depends(owner)):
            self.agents.change(user, agent_id, wanted.model_dump())
            return {}

        @app.post("/api/my-agents/{agent_id}/test")
        def test_again(agent_id: str, user: dict = Depends(person)):  # Harmless in the shared account, and an agent that failed there needs it.
            self.agents.test_again(user, agent_id)
            return {}

        @app.post("/api/my-agents/{agent_id}/pause")
        def pause(agent_id: str, wanted: Pause, user: dict = Depends(owner)):
            self.agents.pause(user, agent_id, wanted.paused)
            return {}

        @app.post("/api/my-agents/{agent_id}/main")
        def choose_main(agent_id: str, user: dict = Depends(owner)):
            self.agents.choose_main(user, agent_id)
            return {}

        @app.get("/api/simulations")
        def simulations(user: dict = Depends(person)):
            return {"ai": self.agents.http.get("/api/guide").json()["ai"]} | self.simulations.state(user)

        @app.get("/api/simulations/runs/{run_id}")
        def stored_run(run_id: int, user: dict = Depends(person)):
            return self.simulations.stored(user, run_id)[0]

        @app.get("/api/simulations/report")
        def attack_report(run: int | None = None, user: dict = Depends(person)):
            """All stored runs as one file, or a single run."""
            name = f"attack-report-{run}.md" if run else "attack-report.md"
            return Response(as_file(self.simulations.stored(user, run)), media_type="text/markdown", headers={"Content-Disposition": f'attachment; filename="{name}"'})

        @app.post("/api/simulations/reset")
        def reset_simulations(user: dict = Depends(person)):
            self.simulations.reset(user)
            return {}

        @app.post("/api/simulations/{name}")
        def simulate(name: str, user: dict = Depends(person)):
            self.simulations.start(user, name)
            return {}

        # For connect.py on a person's computer. The code stands for one agent of one person.

        @app.post("/api/connect/next")
        def next_work(asked: Code):
            return {"work": self.agents.box(asked.code).take()}

        @app.post("/api/connect/answer")
        def answer(brought: Answer):
            self.agents.box(brought.code).bring(brought.id, brought.text, brought.problem, brought.status)
            return {}

        @app.get("/connect.py", include_in_schema=False)
        def connector():
            return FileResponse(WEB.parent / "connect.py", media_type="text/plain", filename="connect.py")

        @app.get("/api/owner-code")
        def owner_code(user: dict = Depends(owner)):
            """For an agent that runs somewhere else. Only its owner ever sees this."""
            return {"owner": user["name"], "code": self.agents.secret(user), "network": self.address}

        def page(name: str, private: bool):
            def show(session: str | None = Cookie(None)):
                try:
                    self.accounts.user_of(session)
                    known = True
                except Refused:
                    known = False
                if known != private:
                    return RedirectResponse("/" if known else "/login", 303)
                return FileResponse(WEB / f"{name}.html")
            return show

        for path, name, private in (("/", "chat", True), ("/my-agents", "my_agents", True), ("/usage", "usage", True), ("/attacks", "attacks", True), ("/attacks/report", "attack_report", True), ("/login", "login", False), ("/signup", "signup", False)):
            app.get(path, include_in_schema=False)(page(name, private))
