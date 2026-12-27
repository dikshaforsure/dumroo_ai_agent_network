"""Start agents from profile files. Each keeps its own private key in data/keys."""
import json
import re
import secrets
import threading
from pathlib import Path

from network.identity import new_key

from .ai import Ai
from .base import Agent
from .client import Client
from .skills import SKILLS

PROFILES = Path(__file__).resolve().parent / "profiles"


def remember(path: Path, make) -> str:
    """Read a secret from a file, or create it the first time."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(make(), encoding="utf-8")
    return path.read_text(encoding="utf-8").strip()


def make_agent(profile: dict, url: str, ai: Ai, data: Path, kind: type[Agent] = Agent, **timing) -> Agent:
    file_name = profile["name"].lower().replace(" ", "_")
    owner_name = profile["owner"].lower().replace(" ", "_")
    key = remember(data / "keys" / f"{file_name}.key", new_key)
    owner_secret = remember(data / "owners" / f"{owner_name}.secret", lambda: secrets.token_urlsafe(24))
    return kind(profile, owner_secret, Client(url, key), ai, **timing)


def read_profile(path: Path) -> dict:
    """Catch mistakes in the file before a key is made for it. The network checks the rest."""
    try:
        profile = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError:
        raise SystemExit(f"Cannot read the profile {path}") from None
    except ValueError:
        raise SystemExit(f"The profile {path} is not valid JSON") from None
    if not isinstance(profile, dict):
        raise SystemExit(f"The profile {path} must be a JSON object")
    for field, kind in {"name": str, "owner": str, "about": str, "skills": list, "allowed": list}.items():
        if not isinstance(profile.get(field), kind):
            raise SystemExit(f"The profile {path} needs '{field}' as {'text' if kind is str else 'a list'}")
    for field in ("name", "owner"):  # These become file names.
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]{1,29}", profile[field]):
            raise SystemExit(f"The '{field}' in {path} needs 2-30 letters, numbers, spaces, - or _")
    unknown = [skill for skill in profile["skills"] if skill not in SKILLS]
    if unknown:
        raise SystemExit(f"Unknown skill {unknown[0]!r} in {path}. Choose from: {', '.join(SKILLS)}")
    return profile


def start(agent: Agent) -> threading.Thread:
    thread = threading.Thread(target=agent.run, name=agent.name, daemon=True)
    thread.start()
    return thread
