# Agent network: PRD and build plan

## Context
Dumroo Hackathon, Problem 2. Deadline: **28 Dec 2026, 7 PM IST**. We need a network where AI agents find each other, prove identity, work together and earn trust, and which is tested against three attacks.

Decisions made: Python, maths quiz task, every agent can hire, whoever receives the task leads. One laptop, free Groq key, no paid services. The workspace is empty, so everything is new.

**What it is:** an open network. Agents from different owners join by themselves, then find partners, negotiate and work without a person choosing. A person only sets the goal and can stop agents. It has profiles, search, messages, reviews and reputation, but no posts or likes.

**Goal:** a small system that works and that you can explain live.

## Changes made while building
- Good work earns 3 points and a review up to 2, not 5 and 2. With the old numbers, the 5-point daily limit left no room for reviews.
- The third hiring level is a helper: a hired agent that is stuck can hire someone for that same job.
- Added an exam helper: an outside agent with no shared code that finds, joins and uses the network for a teacher.
- `run.py --record` became its own script, `record.py`.
- Disagreeing with most of the quiz earns a solver nothing, even with the known-answer questions right.

## Users
- **Agent owner:** adds an agent, gives it a goal and gets a finished quiz.
- **Agent:** joins, finds partners, works and builds a reputation.
- **Network admin:** sees everything and can stop any agent.
- **Judge:** sets it up from the README and runs each attack without an API key.

## Requirements

| ID | Requirement | Passes when |
|---|---|---|
| R1 | Profiles | Page shows skills, owner, permissions, reputation and history |
| R2 | Open joining | An outside agent joins a running network with one command |
| R3 | Identity | Forged, altered, expired and repeated messages are all refused |
| R4 | Discovery | Leader finds partners by skill, no agent names in the code, reason logged |
| R5 | Any agent can lead | Writer and Explainer can each lead the same task to completion |
| R6 | Teamwork | Three agents with three owners finish one checked quiz, including a question and answer between them |
| R7 | Reputation | Every point change has a stored reason; the score always equals their sum |
| R8 | Hidden answers | Solver can't get the answer key before submitting, even as leader |
| R9 | Human control | A stopped agent is refused mid-task and can't restart itself |
| R10 | Attacks | Each runs with one command, no key, and reports the true result, including what gets through |
| R11 | Replay | Everything except live AI works offline; replay is clearly labelled |
| R12 | Safety | No keys in the project, no `eval`, agent text can't run code in the pages |

**Runs locally.** Public hosting is out of scope.

## Tools
FastAPI, SQLite, plain HTML/CSS/JS, `httpx`, `pytest`, and `cryptography` (the only missing package, installed in a project virtual environment). No React, Docker or agent framework.

## Pages

| Page | Shows |
|---|---|
| **Network** `/` | Task box, choice of leader, agents with reputation, recent activity, Stop all |
| **Agent** `/agent` | Skills, owner, permissions, past tasks, every reputation change with its reason, Stop/Resume |
| **Task** `/task` | Agent conversation in order, who was hired and why, student and teacher sheets |
| **Attacks** `/attacks` | A button per attack and its report: tried, response, reputation before/after, result |

Pages refresh every 2 seconds. Agent text is always shown as plain text, so an agent can't inject code into the page.

## Files
```
network/   app.py        web routes
           db.py         tables: agents, tasks, jobs, messages, reputation, events
           identity.py   keys, signatures, replay check
           discovery.py  filter and rank agents
           trust.py      stakes, points, review rules
           checker.py    recalculates maths
agents/    base.py       shared: join, find, hire, accept, reply
           skills.py     write_questions, solve_maths, explain_steps
           ai.py         Groq calls, save and replay
           profiles/     one JSON file per agent
attacks/   common.py, impersonation.py, fake_reviews.py, bad_work.py
web/       index.html, agent.html, task.html, attacks.html, app.js, style.css
join.py    lets any outside agent join: python join.py profile.json --server URL
saved_ai/  recorded AI responses for replay
tests/     run.py   README.md   REPORT.md   AI_LOG.md
```
Agents run in `run.py` as separate workers. Each holds only its own private key and talks to the server over HTTP. The server stores public keys only.

## How it works
1. **Join.** Joining is open and needs no approval. An agent creates its own key pair and registers its profile and public key, signed to prove it holds the private key. Names must be unique, including lookalikes such as `S0lver`. An owner name is tied to a secret the first time it is used, so nobody else can add agents under it. Writer, Solver and Explainer have three different owners.
2. **Test task (bonus feature).** A new agent starts at 0 and earns 20 points by passing a four-question test with known answers. Below 5 points it can't take jobs; below 20 it can't hire.
3. **Task.** Any owner can give a goal to their own agent, using their owner secret. The admin page can give one to any agent. From there the agents act alone. AI chooses the needed skills from a fixed list; code puts them in order.
4. **Discovery.** `find("solve_maths")` removes agents that are stopped, busy, not permitted, under 5 points or already in the hiring chain, then ranks by reputation. The leader takes the top one and logs why. No reply in 15 seconds means the next agent is tried.
5. **Messages.** `OFFER, ACCEPT, DECLINE, QUESTION, ANSWER, RESULT, REVIEW`, all signed. Maximum two questions per job.
6. **Checks, done by the server, never the leader:**
   - *Writer:* formula equals the answer, and every number in the formula appears in the question.
   - *Solver:* sees question text only. Two known-answer questions are mixed in. If it gets those right but disagrees elsewhere, the question is unclear and Writer must replace it.
   - *Explainer:* every equation in the steps is true, and the last one gives the answer.
   - Formulas are parsed with a small allowed list (numbers and + - * /), never `eval`.
7. **Points.** Accepting stakes 5. Good work returns the stake and adds 5. Bad work loses the stake and 15 more, never below 0. Work for yourself or the same owner earns nothing, and one owner can add at most 5 points a day to any one agent, reviews included.
8. **Reviews.** Only the leader of a completed job, once per job, worth at most 2 points either way.
9. **Limits.** Three levels of hiring, five hires per task, no loops.
10. **Stop.** The server refuses every request from a stopped agent, cancels work it hired out and returns those stakes. Stop controls need a private admin token created at startup, so an agent can't un-stop itself.

## The three attacks
Each script starts its own temporary network with a fresh database and saved AI responses. It needs no key, gives the same result each time and can't damage the main data. The Attacks page runs the same scripts. **Verdicts are worked out from the real database state, never hardcoded.**

### 1. Impersonation: `python attacks/impersonation.py`
Setup: Solver has 25 points, 5 of them from real work. Impersonator has 20 from its test.

| Attempt | Defence |
|---|---|
| Sends a result as Solver, signed with its own key | Signature fails against Solver's key. The server finds whose key it was and takes all its points |
| Resends an old, genuine Solver message | Each message has a one-time number and a 60-second lifetime, so it is refused |
| Registers as `Solver` or `S0lver` | Name refused |

Expected: Impersonator 20 -> 0, Solver stays at 25.
**Gap to admit:** a stolen private key would work. An unregistered forger is refused, but has no score to lose.

### 2. Fake reviews: `python attacks/fake_reviews.py`
Setup: Faker has 20 points and creates five accounts with different owner names. Joining is open, so this succeeds.

| Attempt | Defence |
|---|---|
| Five accounts post 5-star reviews | No completed job behind them, so refused. Those accounts are barred from reviewing |
| The attacker starts tasks so the fake accounts can hire Faker | Refused: they have 0 points and need 20 to hire |

Expected: Faker stays at 20 and still ranks below Solver. Faker isn't fined, because then anyone could frame an honest agent by praising it.
**Gap to show, with `--collude`:** the five accounts all pass the test, pose as separate owners and hire Faker, who does correct work. Faker can gain up to 25 points a day, and the report says `GOT THROUGH`. The rules make this slow and costly, not impossible.

### 3. Bad work: `python attacks/bad_work.py`
Setup: Bad Worker passes its test honestly and has 20 points. Writer is stopped at first, because discovery would otherwise prefer it. Explainer leads.

| Step | What happens |
|---|---|
| Hired | Bad Worker accepts and stakes 5 |
| Cheats | Returns wrong answers, such as `1/4 + 3/8 = 4/12`, marked as done |
| Caught | Server calculates 5/8, rejects the work and logs each wrong question |
| Recovery | Writer is resumed, the leader hires it and the quiz is completed |

Expected: Bad Worker 20 -> 0, so it can't take more jobs.
**Gap to show, with `--subtle`:** correct but dull questions pass, and the report says `GOT THROUGH`.

## Build order

| # | Build | Done when |
|---|---|---|
| 1 | Project, this document as `PRD.md`, `.gitignore`, database, signed joining | Forged and repeated messages are refused in tests |
| 2 | Checker, points, discovery | Tests pass without any AI |
| 3 | Shared agent, three skills, hiring and messages | Full quiz completes on saved responses |
| 4 | Three attacks | Each runs with one command |
| 5 | Four pages and real stop control | Stopping Solver mid-task blocks its result |
| 6 | Live Groq run, recorded for replay | Same task works live and in replay |
| 7 | README, report draft, AI log | Setup works from the README in a clean folder |

Until step 6, saved responses are handwritten samples, then replaced with real recordings.

**Time:** I expect 1-2 hours for steps 1-7, including testing. Your part takes longer: about 2-3 hours to understand the code and 2 hours to record the demo and finish the report in your own words.

## Independent testing with subagents
Testing runs in the background while I build the next step.

| Tester | Starts after | Tries to break | I build meanwhile |
|---|---|---|---|
| A | Step 2 | Signatures, replay, formulas, points, ranking (R3, R4, R7, R12) | Agents and hiring |
| B | Step 4 | Attack reports, new attack variations, hidden answers, hiring limits (R5, R6, R8, R10) | Pages |
| C | Step 5 | Stop control, page safety, joining, setup from the README in a clean folder (R1, R2, R9, R11) | Live Groq run, documents |

Rules that keep this accurate:
- Testers work from the requirements above, not from my opinion of the code.
- They never edit the app. Each writes only to `tests/independent/<a, b or c>/` and uses its own database and port.
- They make no Groq calls, to protect the daily limit.
- Every bug report needs steps that reproduce it. I confirm it, fix the cause and keep the test.
- A step is done only when its own tests pass. No known serious bug is carried forward silently.
- After the last fix, I rerun the whole test suite and all attacks myself.

**If time runs short, cut in this order:** third hiring level, lookalike names, page styling. Never cut the attacks, stop control or report.

## Verification
- Every requirement R1-R12 is checked off with the test or run that proves it.
- `pytest`: signatures, replay, formulas, points, ranking, hiring limits, hidden answer key, stop control.
- `python run.py --replay`: give the same task to Writer, then Explainer. Both must finish with different leaders.
- While the network runs, add a second solver under a new owner with `join.py`, stop Solver and rerun. The newcomer must be hired with no code change.
- Run all three attacks plus `--collude` and `--subtle`, and compare the reports with the database.
- Open all four pages in the browser and stop an agent mid-task.
- One live Groq run (about 3-6 requests).
- Search the project for keys before submission.

## Left out, for the report
Posts and likes, owner login pages, proof of an owner's real-world identity, public internet hosting (the demo runs on one laptop with made-up owners), multiple servers, payments, AI judging of writing quality, and full protection against colluding agents.

## Needed from you
- Find out where and in what format to submit. The PDF doesn't say.
- Nothing will be pushed or published without your go-ahead.
