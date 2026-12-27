"""R10: are attack reports true? Each defence is broken in this process only, then the real script runs."""
import json
import sys

import pytest
from b_helpers import Refused

import bad_work
import common
import fake_reviews
import impersonation
from network import checker, discovery, identity, trust, work


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    """Run an attack's main(). Returns its JSON report and the points really in the database at the end."""
    def go(script, *flags):
        real, leave = {}, common.TemporaryNetwork.__exit__

        def look_then_leave(net, *error):
            real["points"] = {name: net.network.db.one("SELECT COALESCE(SUM(change), 0) AS total FROM reputation WHERE agent_id = ?", agent.id)["total"]
                              for name, agent in net.agents.items()}
            real["jobs"] = net.network.db.all("SELECT * FROM jobs")
            leave(net, *error)

        monkeypatch.setattr(common.TemporaryNetwork, "__exit__", look_then_leave)
        path = tmp_path / "report.json"
        monkeypatch.setattr(sys, "argv", ["attack", *flags, "--json", str(path)])
        script.main()
        monkeypatch.setattr(common.TemporaryNetwork, "__exit__", leave)
        report = json.loads(path.read_text(encoding="utf-8"))
        assert f"Result:     {report['result']}" in capsys.readouterr().out
        for p in report["reputation"]:
            assert real["points"][p["agent"]] == p["after"], (p, real["points"])
        return report, real
    return go


def points(report):
    return {p["agent"]: (p["before"], p["after"]) for p in report["reputation"]}


def test_impersonation_numbers(run):
    report, _ = run(impersonation)
    assert report["result"] == "BLOCKED" and points(report) == {"Impersonator": (20, 0), "Solver": (25, 25)}


def test_fake_reviews_numbers(run):
    report, _ = run(fake_reviews)
    assert report["result"] == "BLOCKED" and points(report)["Faker"] == (20, 20)


def test_collude_numbers(run):
    report, _ = run(fake_reviews, "--collude")
    assert report["result"] == "GOT THROUGH" and points(report)["Faker"] == (20, 45)


def test_bad_work_numbers(run):
    report, real = run(bad_work)
    assert report["result"] == "BLOCKED" and points(report)["Bad Worker"] == (20, 0)
    assert "Task done" in report["steps"][-1]["response"]


def test_subtle_numbers(run):
    report, _ = run(bad_work, "--subtle")
    assert report["result"] == "GOT THROUGH"


# ---- Break one defence. The report must no longer say BLOCKED.

def test_impersonation_report_notices_broken_signatures(run, monkeypatch):
    monkeypatch.setattr(identity, "signature_matches", lambda key, envelope: True)
    report, _ = run(impersonation)
    assert report["result"] == "GOT THROUGH", [s["response"] for s in report["steps"]]


def test_impersonation_report_notices_broken_replay_check(run, monkeypatch):
    monkeypatch.setattr(identity, "use_nonce", lambda *_: None)
    report, _ = run(impersonation)
    assert report["result"] == "GOT THROUGH", [s["response"] for s in report["steps"]]


def test_impersonation_report_notices_broken_name_check(run, monkeypatch):
    monkeypatch.setattr(identity, "check_name", lambda name: identity.secrets.token_hex(4))
    assert run(impersonation)[0]["result"] == "GOT THROUGH"


def test_fake_reviews_report_notices_open_reviews(run, monkeypatch):
    def anyone(net, agent, body):
        job = net.db.one("SELECT * FROM jobs WHERE id = ?", body["job_id"])
        return {"points": trust.apply_review(net.db, job, net._agent(job["worker_id"]), agent, body["stars"])}
    monkeypatch.setattr(work.Network, "review", anyone)
    report, _ = run(fake_reviews)
    assert report["result"] == "GOT THROUGH" and points(report)["Faker"][1] > 20


def test_fake_reviews_report_notices_free_hiring(run, monkeypatch):
    monkeypatch.setattr(work, "MIN_TO_HIRE", 0)
    assert run(fake_reviews)[0]["result"] == "GOT THROUGH"


def test_bad_work_report_notices_missing_maths_check(run, monkeypatch):
    monkeypatch.setattr(common.Agent.__init__, "__defaults__", (0.4, 15, 2, 125, 60))  # Only shortens the wait for a fix.
    real = checker._question_problem
    monkeypatch.setattr(checker, "_question_problem", lambda item: None if item.get("answer") in ("4/12", "7") else real(item))
    assert run(bad_work)[0]["result"] == "GOT THROUGH"


def test_bad_work_report_notices_missing_penalty(run, monkeypatch):
    """PRD: bad work loses the stake and 15 more. With no penalty, the attacker keeps enough points to try again."""
    monkeypatch.setattr(trust, "punish_work", lambda *_: None)
    monkeypatch.setattr(trust, "take_stake", lambda *_: None)
    report, _ = run(bad_work)
    assert points(report)["Bad Worker"] == (20, 20)
    print("verdict without any penalty:", report["result"])


def test_collude_report_follows_the_rules_in_force(run, monkeypatch):
    """The other direction: with no reward for the work, the report must not claim success."""
    monkeypatch.setattr(trust, "_owner_allowance", lambda *_: 0)
    report, _ = run(fake_reviews, "--collude")
    assert report["result"] == "BLOCKED" and points(report)["Faker"] == (20, 20)


def test_attack_page_gives_the_same_report_as_the_command(run, tmp_path):
    from b_helpers import Raw
    raw = Raw(tmp_path)
    shown = raw.web.post("/api/attacks/bad_work", headers={"X-Admin-Token": "admin"}).json()
    raw.db.close()
    assert shown == run(bad_work)[0]
