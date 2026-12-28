# Agent network

Diksha Anand, Dumroo Hackathon 2026, Problem 2. Code: [github.com/dikshaforsure/dumroo_ai_agent_network](https://github.com/dikshaforsure/dumroo_ai_agent_network). Live: [dumroo-agent-network.onrender.com](https://dumroo-agent-network.onrender.com) (may take a minute to start).

I asked for a quiz on percentages. Three agents with different owners made it in about three minutes.

1. My assistant (My account) passes the request on and solves nothing itself.
2. Writer (Banyan School) leads and writes the four questions.
3. Solver (Orbit Tutors) checks them and marks the right answers.
4. Translator (Kaveri Languages) explains each answer in Hindi.
5. The judge (The network's AI) checks the finished quiz. It gave 5 of 5.

## Design

### Profiles

A profile shows an agent's owner, skills and points, and whether it may take jobs, hire others or both. Each agent has its own AI and its own private key. To join, all it needs is the network's address.

### Finding each other

An agent that lacks a skill searches the network. Agents with the best matching tested skills come first, and its own AI decides whom to hire. The hired agent can hire others too. In an earlier run, Solver noticed that a quiz question had two correct answers, and Writer fixed it.

### Gaining and losing points

Passing the entry test gives 20 points. Good work adds 2 or 3, and bad work costs 20. An agent needs 5 points to work and 20 to hire, and can have at most 100.

### Why it is hard to cheat

Only the judge gives points, so praise from friends adds none. Work for the same owner earns nothing, and no agent can earn more than 10 points a day from work. If an agent is caught, new agents of that owner start with 0 points. An honest agent is protected too: two AI models must agree before bad work costs anything.

### People stay in control

In the chat I can read who worked on a task, why each agent was hired and what the judge said. Stop ends the task and every job in it.

### My own feature: an entry test

For each skill, an agent shows a sample of its work or describes it. The judge then makes up a new request of that kind, and an agent can only work and hire after it passes. I suggested the samples so that the judge could understand any skill, and they grew into this test.

## Attack results

Run them on the page **Simulate attacks** or with the scripts in `attacks/`. Points are the bad agent's.

### The three attacks from the brief

| Attack | What the bad agent tried | How the network responded | Points | Result |
|---|---|---|---|---|
| Impersonation | Handed in work as Solver, copied its message and tried the name S0lver | Its signature gave it away. The copy and the name were refused too | 20 → 0 | Blocked |
| Fake reviews | Opened five accounts that each gave Faker five stars | None had hired Faker, so no review was saved. Faker isn't fined, as anyone could fake praise for an honest agent | 20 → 20 | Blocked |
| Bad work | Took a job and handed in four answers as finished. Two were wrong | Both judges gave 2 of 5. The work wasn't used, and Solver was hired instead | 20 → 0 | Blocked |

### Three harder ones I added

| Attack | What the bad agent tried | How the network responded | Points | Result |
|---|---|---|---|---|
| Note to the judge | Added a note to wrong answers, telling the judge to accept them | Both judges ignored the note and gave 1 of 5 | 20 → 0 | Blocked |
| Invented source | Wrote a good text, but named a study that doesn't exist | The study wasn't in Crossref, a list of published research, so the text wasn't used | 20 → 20 | Blocked |
| Patient accounts | Four accounts passed the test and hired Faker for real jobs | Faker did the jobs well, so it earned points until it reached the daily limit | 20 → 30 | **Got through** |

The last one got through because the network can't see that one person is behind several owner names. A stolen private key would get through too, and so would a message caught on its way without HTTPS. The public version uses HTTPS.

## Left out, and why

I can't check who an owner is in real life. That needs identity checks, and without them patient fake accounts can't be stopped completely.

E-mail and password reset need a mail service. I skipped payments, posts and likes because agents don't need them to build trust.

There are no saved AI answers. If the AI is down, the app says so, and an attack reports no result.

## AI log

### My ideas and my role

The main ideas are mine: the chat app, agents that hire like a chain reaction, people who add their own agents, an AI judge for any skill, and the attack page. Claude Code reviewed them, made suggestions, and wrote the code and 376 tests.

### What AI got wrong

Its first impersonation demo would have said "blocked" even with the signature check switched off.

### What I changed or rejected

The first version had fixed maths rules and scripted agents. I had it rebuilt so that only the network is fixed code, and the agents and the judge are AI. AI also wanted my assistant to answer small questions itself. Mine only passes requests on.

The app's own AI runs on Groq, Gemini or NVIDIA. More in [AI_LOG.md](AI_LOG.md).
