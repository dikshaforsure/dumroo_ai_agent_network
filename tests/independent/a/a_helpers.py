"""Shared builders for tester A. No network, no AI."""
import json
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from network import identity, trust
from network.config import Settings
from network.identity import id_of, new_key, public_key_of, seal
from network.work import Network

ALL = ["write_questions", "solve_maths", "explain_steps"]
QUESTIONS = [
    {"text": "Asha has 1/4 kg and buys 3/8 kg more. How much in total?", "formula": "1/4 + 3/8", "answer": "5/8"},
    {"text": "A bag of 24 pens is split among 6 children. How many each?", "formula": "24 / 6", "answer": "4"},
    {"text": "A tank has 57 litres and 12 are used. How many are left?", "formula": "57 - 12", "answer": "45"},
    {"text": "There are 7 rows of 8 chairs. How many chairs?", "formula": "7 * 8", "answer": "56"},
]


def make_net(path, **changes) -> Network:
    return Network(Settings(database=str(path), admin_token="t", **({"test_seed": 7} | changes)))


def signed(key, action, body, **changes) -> dict:
    """A correctly signed envelope whose nonce, time or agent_id we choose."""
    envelope = seal(key, action, body)
    envelope.pop("signature")
    envelope |= changes
    signature = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(key)).sign(identity._bytes_to_sign(envelope))
    return envelope | {"signature": signature.hex()}


def register_body(key, name="Solver", owner="Olive", **changes) -> dict:
    return {"public_key": public_key_of(key), "name": name, "owner": owner, "owner_secret": f"secret-of-{owner.lower()}-000000",
            "about": "An agent", "skills": ALL, "allowed": ["take_jobs", "hire_agents"]} | changes


class Member:
    def __init__(self, net, name, owner, skills=ALL, tested=None, **changes):
        self.net, self.name, self.owner, self.key = net, name, owner, new_key()
        net.register(seal(self.key, "register", register_body(self.key, name, owner, skills=list(skills), **changes)))
        self.id = id_of(public_key_of(self.key))
        for skill in (skills if tested is None else tested):
            self.pass_test(skill)

    def act(self, action, **body):
        return self.net.act(seal(self.key, action, body))

    @property
    def score(self):
        return trust.score(self.net.db, self.id)

    @property
    def row(self):
        return self.net.db.one("SELECT * FROM agents WHERE id = ?", self.id)

    def pass_test(self, skill):
        job = self.act("start_test", skill=skill)
        reply = self.act("result", job_id=job["job_id"], work=good_work(self.net, job["job_id"]))
        assert reply["ok"], reply
        return job["job_id"]


def job(net, job_id):
    return net.db.one("SELECT * FROM jobs WHERE id = ?", job_id)


def good_work(net, job_id, wrong_quiz=False):
    """Correct work for any job, read from the database."""
    j = job(net, job_id)
    payload = json.loads(j["payload"])
    if j["skill"] == "write_questions":
        return QUESTIONS[:payload["count"]]
    if j["skill"] == "solve_maths":
        return [{"no": i["no"], "answer": "999999" if wrong_quiz and i["quiz_no"] else i["answer"]} for i in json.loads(j["secret"])]
    return [{"no": q["no"], "steps": [{"note": "Check", "equation": f"{q['answer']} + 1 - 1 = {q['answer']}"}]} for q in payload["questions"]]


def start(net, leader, skills=ALL, count=2):
    task = net.start_task("Make a quiz", leader.id)["task_id"]
    leader.act("plan", task_id=task, skills=skills, topic="fractions", grade=5, count=count)
    return task


def hire(hirer, worker, task, skill, accept=True):
    job_id = hirer.act("offer", task_id=task, skill=skill, worker_id=worker.id)["job_id"]
    if accept:
        worker.act("accept", job_id=job_id)
    return job_id


def deliver(worker, job_id, **how):
    return worker.act("result", job_id=job_id, work=good_work(worker.net, job_id, **how))


def age(net, seconds):
    """Pretend every recorded nonce is this much older."""
    net.db.run("UPDATE nonces SET time = time - ?", seconds)


def check_ledger(net):
    """Invariant: every score is the sum of its ledger, never dips below 0, and no closed job still holds a stake."""
    for agent in net.db.all("SELECT id, name FROM agents"):
        total = 0
        for row in net.db.all("SELECT change, reason FROM reputation WHERE agent_id = ? ORDER BY id", agent["id"]):
            total += row["change"]
            assert total >= 0, f"{agent['name']} went to {total}"
            assert row["reason"].strip()
        assert total == trust.score(net.db, agent["id"])
    for j in net.db.all("SELECT * FROM jobs WHERE status != 'accepted'"):
        assert j["stake"] == 0, j
