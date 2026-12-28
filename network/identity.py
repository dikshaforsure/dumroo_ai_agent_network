"""Who sent this? Every agent signs every message with a private key only it holds."""
import hashlib
import hmac
import json
import re
import secrets
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from . import trust
from .config import Refused, Settings
from .db import Database

SIGNED_FIELDS = ("agent_id", "action", "body", "nonce", "time")
EMPTY_WORDS = ("the", "real", "official", "original", "verified", "agent", "bot", "ai")
OWN_NAMES = ("network", "judge", "admin")
LOOKALIKES = str.maketrans("0134578i", "oleastbl")


def new_key() -> str:
    return Ed25519PrivateKey.generate().private_bytes_raw().hex()


def public_key_of(private_key: str) -> str:
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(private_key)).public_key().public_bytes_raw().hex()


def id_of(public_key: str) -> str:
    """An agent's id comes from its key, so nobody can choose somebody else's id."""
    return hashlib.sha256(bytes.fromhex(public_key)).hexdigest()[:20]


def _bytes_to_sign(envelope: dict) -> bytes:
    signed = {field: envelope[field] for field in SIGNED_FIELDS}
    return json.dumps(signed, sort_keys=True, separators=(",", ":")).encode()


def seal(private_key: str, action: str, body: dict, agent_id: str | None = None) -> dict:
    """Build a signed message, for tests and attacks. Real agents bring their own code. `agent_id` claims to be someone else."""
    envelope = {
        "agent_id": agent_id or id_of(public_key_of(private_key)),
        "action": action,
        "body": body,
        "nonce": secrets.token_hex(16),
        "time": int(time.time()),
    }
    key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(private_key))
    return envelope | {"signature": key.sign(_bytes_to_sign(envelope)).hex()}


def signature_matches(public_key: str, envelope: dict) -> bool:
    try:
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key))
        key.verify(bytes.fromhex(envelope["signature"]), _bytes_to_sign(envelope))
        return True
    except (InvalidSignature, ValueError):
        return False


def check_readable(data) -> None:
    """Refuse broken characters here, or they would crash whoever has to read them later."""
    try:
        json.dumps(data, ensure_ascii=False).encode()
    except (UnicodeEncodeError, RecursionError):
        raise Refused(422, "This message contains text that cannot be read") from None


def check_fresh(envelope: dict, settings: Settings) -> None:
    check_readable(envelope)
    if abs(int(time.time()) - envelope["time"]) > settings.message_lifetime:
        raise Refused(401, "This message has expired")


def open_envelope(db: Database, envelope: dict, settings: Settings) -> dict:
    """Return the agent that really sent this message, or refuse it."""
    check_fresh(envelope, settings)
    agent = db.one("SELECT * FROM agents WHERE id = ?", envelope["agent_id"])
    if not agent:
        raise Refused(401, "Unknown agent")
    if not signature_matches(agent["public_key"], envelope):
        _punish_forger(db, envelope, agent)
        raise Refused(401, f"The signature does not match {agent['name']}'s key")
    use_nonce(db, envelope, settings)
    return agent


def use_nonce(db: Database, envelope: dict, settings: Settings) -> None:
    """Each message works once. Old numbers can go, because their messages have expired."""
    db.run("DELETE FROM nonces WHERE time < ?", time.time() - 3 * settings.message_lifetime)
    if db.one("SELECT 1 FROM nonces WHERE agent_id = ? AND nonce = ?", envelope["agent_id"], envelope["nonce"]):
        db.event("blocked", "A repeated message was refused", "Each signed message works only once",
                 agent_id=envelope["agent_id"])
        raise Refused(409, "This message was already used")
    db.add("nonces", agent_id=envelope["agent_id"], nonce=envelope["nonce"], time=time.time())


def _punish_forger(db: Database, envelope: dict, victim: dict) -> None:
    """If the forged message was signed by another member's key, that member loses all its points.

    Nobody can be framed: the signature covers the claimed id, so only the key holder could have made it.
    """
    for member in db.all("SELECT * FROM agents WHERE id != ?", victim["id"]):
        if signature_matches(member["public_key"], envelope):
            trust.change(db, member["id"], -trust.score(db, member["id"]), "forgery", f"Pretended to be {victim['name']}")
            db.event("blocked", f"{member['name']} pretended to be {victim['name']}",
                     f"The signature does not match {victim['name']}'s key", agent_id=member["id"])
            return
    db.event("blocked", f"Someone outside the network pretended to be {victim['name']}",
             "The signature matches no member's key", agent_id=victim["id"])


def check_name(name: str) -> str:
    """Return the form used to compare names, so S0lver counts as Solver."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]{1,29}", name):
        raise Refused(422, "Names need 2-30 letters, numbers, spaces, - or _")
    whole = re.sub(r"[ _-]", "", name.lower())
    plain = re.sub(r"\d+$", "", whole)  # Solver 2 is Solver,
    while shorter := next((s for word in EMPTY_WORDS for s in (plain.removeprefix(word), plain.removesuffix(word)) if s != plain and len(s) > 2), None):
        plain = shorter  # and so are TheSolver, Solver Bot and Solvers.
    plain = plain.removesuffix("s") if len(plain) > 3 else plain
    key = looks_like(whole if plain in ("", *EMPTY_WORDS) else plain)
    if key in map(looks_like, OWN_NAMES):
        raise Refused(409, "This name belongs to the network")
    return key


def looks_like(name: str) -> str:
    key = re.sub(r"[ _-]", "", name.lower()).translate(LOOKALIKES)
    return key.replace("rn", "m").replace("vv", "w")


def check_owner(db: Database, owner: str, secret: str) -> None:
    """The first use of an owner name sets its secret. After that, only the holder can use the name."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]{1,29}", owner):
        raise Refused(422, "Owner names need 2-30 letters, numbers, spaces, - or _")
    if len(secret) < 16:
        raise Refused(422, "The owner secret needs at least 16 characters")
    digest = hashlib.scrypt(secret.encode(), salt=owner.lower().encode(), n=2**12, r=8, p=1).hex()
    known = db.one("SELECT * FROM owners WHERE name_key = ?", looks_like(owner))
    if not known:
        db.add("owners", name_key=looks_like(owner), name=owner, secret_hash=digest)
    elif known["name"].lower() != owner.lower():
        raise Refused(409, f"The owner name {owner} is too close to {known['name']}")
    elif not hmac.compare_digest(known["secret_hash"], digest):
        raise Refused(403, f"Wrong secret for owner {owner}")
