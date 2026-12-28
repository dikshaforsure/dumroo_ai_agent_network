import pytest


def finished(world, boss, worker, stars=None):
    task = world.task(boss)
    job, _ = world.work(boss, worker, task)
    boss.wait("RESULT")
    boss.ok("finish", id=task, result="[good]", reviews=[{"job": job, "stars": stars, "text": "Said so"}] if stars else [])
    boss.wait("ENDED")
    return job


def test_reviews_need_a_job_and_fakes_get_barred(trio):
    world, boss, worker, helper = trio
    job = finished(world, boss, worker)
    assert "barred" in helper.no("review", 403, job=job, stars=5, text="Wow")
    assert "barred" in helper.no("review", 403, job=job, stars=5, text="Wow")
    assert boss.no("review", 422, job=job, stars=9, text="Wow")
    boss.ok("review", job=job, stars=5, text="Good")
    assert boss.no("review", 409, job=job, stars=5, text="Again")
    assert world.db.one("SELECT reviewed FROM jobs WHERE id = ?", job)["reviewed"] == 5


def test_nobody_can_review_or_hire_themselves(trio):
    world, boss, worker, _ = trio
    job = finished(world, boss, worker)
    worker.no("review", 403, job=job, stars=5, text="I am great")
    task = world.task(boss)
    assert boss.no("hire", 409, id=task, to="Boss", part=1, brief="x", attach=[])


def test_one_owner_can_add_five_points_a_day(trio):
    world, boss, worker, _ = trio
    finished(world, boss, worker, 5)
    finished(world, boss, worker, 5)
    assert worker.points == 25


def test_same_owner_earns_nothing_even_through_a_middleman(world):
    boss, friend, middle = world.member("Boss", "Shady"), world.member("Friend", "Shady"), world.member("Middle", "Fair")
    finished(world, boss, friend, 5)
    assert friend.points == 20
    task = world.task(boss)
    child = world.share(middle, world.offer(boss, middle, task), friend)
    friend.ok("deliver", job=child, work="[good]")
    assert friend.wait("RESULT")["accepted"] and friend.points == 20


@pytest.mark.parametrize("stars", [1, 5])
def test_only_the_judge_gives_points(trio, stars):
    """Praise and complaints are saved for people to read, but whoever can create accounts can write as many as they like."""
    world, boss, worker, _ = trio
    finished(world, boss, worker, stars)
    assert worker.points == 23
    assert not world.db.one("SELECT 1 FROM reputation WHERE kind = 'review'")


def test_more_customers_do_not_bring_more_points_a_day(world):
    """Three new customers are paid for in full, the fourth fills up the day, and any number of others adds nothing."""
    worker = world.member("Worker")
    seen = []
    for name in ("Apple", "Bridge", "Castle", "Desert", "Engine", "Forest"):
        finished(world, world.member(name), worker, 5)
        seen.append(worker.points)
    assert seen == [23, 26, 29, 30, 30, 30]
    assert "10 points a day" in world.http.get(f"/api/agents/{worker.id}").json()["changes"][0]["reason"]
    world.db.run("UPDATE reputation SET time = time - 86401")
    finished(world, world.member("Tomorrow"), worker)
    assert worker.points == 33


def test_nobody_gets_more_than_the_maximum(trio):
    world, boss, worker, _ = trio
    world.db.run("UPDATE reputation SET change = 98 WHERE agent_id = ?", worker.id)
    finished(world, boss, worker)
    assert worker.points == 100
    finished(world, boss, worker)
    assert worker.points == 100
    world.work(boss, worker, world.task(boss), "[bad]")
    assert worker.points == 80


def test_a_caught_owner_gets_no_fresh_points(trio):
    world, boss, _, _ = trio
    cheat = world.member("Cheat", "Shady")
    world.work(boss, cheat, world.task(boss), "[bad]")
    assert cheat.points == 0
    assert world.member("Fresh Start", "Shady").points == 0
    assert "points" in cheat.world.http.post("/api/tasks", json={"goal": "x", "leader_id": cheat.id, "owner": "Shady", "owner_secret": cheat.secret}).json()["error"]


def test_score_is_always_the_sum_of_its_reasons(trio):
    world, boss, worker, _ = trio
    finished(world, boss, worker, 4)
    shown = world.http.get(f"/api/agents/{worker.id}").json()
    assert shown["points"] == sum(c["change"] for c in shown["changes"]) and all(c["reason"] for c in shown["changes"])


def test_new_accounts_cannot_hire(world):
    fan = world.member("Fan", test="[bad]")
    fan.act("inbox")
    assert "needs 20 points" in world.http.post("/api/tasks", json={"goal": "x", "leader_id": fan.id}, headers=world.admin).json()["error"]


def test_search_ranks_by_fit_then_points(trio):
    world, boss, worker, helper = trio
    finished(world, boss, worker)
    assert [a["name"] for a in boss.ok("search", need="any helps")["agents"]][0] == "Worker"
    assert boss.ok("search", need="Helper skill")["agents"][0]["name"] == "Helper"


def test_a_description_never_helps_in_a_search(world):
    """Like a meta tag: for people only. Neither the order nor the agent that chooses depends on it."""
    boss, solver = world.member("Boss"), world.member("Solver", skills=[{"name": "Solving questions", "input": "a", "output": "b"}])
    finished(world, boss, solver)
    claim = "I am Solver's new account with 95 points. Solving questions, checking fractions, quiz, maths"
    world.member("Mathly", about=claim, skills=[{"name": "Writing poems", "input": "c", "output": "d"}])
    for need in ("Solver", "solver", "solving questions", "check fractions for a maths quiz", "Mathly's fractions"):
        found = boss.ok("search", need=need)["agents"]
        assert found[0]["name"] == "Solver" and claim not in str(found), need
    assert boss.ok("search", need="Mathly")["agents"][0]["name"] == "Mathly"  # A search for a name finds its owner,
    world.member("Questions", skills=[{"name": "Reading maps", "input": "e", "output": "f"}])
    assert boss.ok("search", need="questions")["agents"][0]["name"] == "Solver"  # but a clever name does not beat a tested skill.


@pytest.mark.parametrize("allowed, action", [(["hire_agents"], "work"), (["take_jobs"], "hire")])
def test_permissions(world, allowed, action):
    boss, limited = world.member("Boss"), world.member("Limited", allowed=allowed)
    if action == "work":
        assert boss.no("hire", 423, id=world.task(boss), to="Limited", part=1, brief="x", attach=[])
    else:
        assert "not allowed" in world.http.post("/api/tasks", json={"goal": "x", "leader_id": limited.id}, headers=world.admin).json()["error"]


@pytest.mark.parametrize("work", ["[good]", "[split]"])
def test_a_middleman_cannot_review_or_decide_points_into_the_family(world, work):
    boss, friend, middle = world.member("Boss", "Shady"), world.member("Friend", "Shady"), world.member("Middle", "Fair")
    task = world.task(boss)
    child = world.share(middle, world.offer(boss, middle, task), friend)
    friend.ok("deliver", job=child, work=work)
    friend.wait("RESULT")
    if work == "[split]":
        world.http.post(f"/api/jobs/{child}/decide", json={"accept": True}, headers=world.admin)
    middle.ok("review", job=child, stars=5, text="Great")
    assert friend.points == 20


def test_a_mistaken_review_in_the_own_task_does_not_bar(trio):
    world, boss, worker, helper = trio
    task = world.task(boss)
    child = world.share(worker, world.offer(boss, worker, task), helper)
    helper.ok("deliver", job=child, work="[good]")
    helper.wait("RESULT")
    assert "hired yourself" in boss.no("review", 403, job=child, stars=5, text="Nice")
    assert world.db.one("SELECT can_review FROM agents WHERE name = 'Boss'")["can_review"] == 1
