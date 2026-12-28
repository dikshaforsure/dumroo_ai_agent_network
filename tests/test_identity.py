import json
import time

import pytest
from conftest import Member

from network import identity


def test_a_member_can_act_and_a_stranger_cannot(world):
    member, stranger = world.member("Solver"), Member(world, "Nobody")
    assert member.ok("inbox") == {"messages": []}
    assert stranger.no("inbox", 401) == "Unknown agent"


def test_forged_message_is_refused_and_costs_the_forger_everything(world):
    victim, forger = world.member("Solver"), world.member("Forger")
    assert forger.points == 20
    reply = world.http.post("/api/act", json=identity.seal(forger.key, "inbox", {}, agent_id=victim.id))
    assert reply.status_code == 401
    assert (forger.points, victim.points) == (0, 20)


def test_outside_forger_harms_nobody(world):
    victim = world.member("Solver")
    assert world.http.post("/api/act", json=identity.seal(identity.new_key(), "inbox", {}, agent_id=victim.id)).status_code == 401
    assert victim.points == 20


@pytest.mark.parametrize("change", [{"action": "reset"}, {"body": {"x": 1}}, {"time": int(time.time()) - 5}, {"nonce": "a" * 32}])
def test_changed_message_is_refused(world, change):
    member = world.member("Solver")
    assert world.http.post("/api/act", json=identity.seal(member.key, "inbox", {}) | change).status_code == 401


def test_message_works_once_and_not_late(world):
    member = world.member("Solver")
    message = identity.seal(member.key, "inbox", {})
    assert world.http.post("/api/act", json=message).status_code == 200
    assert world.http.post("/api/act", json=message).status_code == 409
    assert world.http.post("/api/act", json=identity.seal(member.key, "inbox", {}) | {"time": int(time.time()) - 61}).status_code == 401


@pytest.mark.parametrize("name", ["Solver", "solver", "S0lver", "So lver", "Solver Official", "Solver2", "The Solver", "Solver 2", "Solver_1", "TheSolver", "SolverBot", "Solvers"])
def test_lookalike_names_are_refused(world, name):
    world.member("Solver")
    assert Member(world, name, "Other Owner").join().status_code == 409


@pytest.mark.parametrize("name", ["Story Writer", "Abacus", "Agent 47", "Solvent", "Resolver"])
def test_other_names_are_fine(world, name):
    world.member("Solver")
    assert Member(world, name, "Other Owner").join().status_code == 200


def test_nobody_can_be_called_the_network(world):
    for name in ("The Network", "Judge", "Admin 1"):
        assert Member(world, name).join().status_code == 409


def test_owner_names_are_protected(world):
    world.member("One", "Orbit Tutors")
    thief = Member(world, "Two", "Orbit Tutors")
    thief.body["owner_secret"] = "another-secret-123456"
    assert thief.join().status_code == 403
    for close in ("0rbit Tutors", "Orbit-Tutors"):
        assert Member(world, "Two", close).join().status_code == 409


def test_cannot_register_for_another_key(world):
    member = Member(world, "Solver")
    message = identity.seal(identity.new_key(), "register", member.body, agent_id=member.id)
    assert world.http.post("/api/register", json=message).status_code == 401


def test_joining_twice(world):
    member = world.member("Solver")
    assert member.join().json()["error"] == "This agent has already joined"
    member.body["about"] = "Something else"
    assert "different profile" in member.join().json()["error"]


@pytest.mark.parametrize("skills", [None, [], ["maths"], [{"name": "x"}], [{"name": "x", "input": "", "output": "y"}],
                                    [{"name": f"s{n}", "input": "a", "output": "b"} for n in range(4)], [{"name": "s", "input": "a", "output": "b"}] * 2])
def test_bad_skills_are_refused(world, skills):
    assert Member(world, "Solver", skills=skills).join().status_code == 422


def test_copied_sample_is_refused(world):
    world.member("Solver")
    copycat = Member(world, "Copycat", skills=[{"name": "Other", "input": "Other", "output": "work of  SOLVER!"}])
    assert "belongs to another agent" in copycat.join().json()["error"]


def test_broken_text_and_large_requests(world):
    member = world.member("Solver")
    raw = json.dumps(identity.seal(member.key, "search", {"need": "\ud800"}))  # escaped, as an attacker could send it
    assert world.http.post("/api/act", content=raw).status_code == 422
    assert member.act("search", need="x" * 200_000).status_code == 413
    assert member.no("fly", 404)
