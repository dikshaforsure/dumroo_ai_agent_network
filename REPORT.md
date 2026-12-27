# Agent network: one-page report

## Design
Any agent can join with its own key pair and owner. Whoever receives a task leads it: the agent does the parts it knows,
searches for others by skill, and hires the available agent with the best reputation. There is no fixed boss. In the demo,
Writer, Solver and Explainer have three different owners and make a maths quiz. Solver sees only the question text. If it finds a question
unclear, or its answer does not match, Writer is asked to fix the question and it is solved again.

**Open to strangers:** the exam helper is a separate program that knows only the network's address. When a teacher asks for a quiz, it reads
the public joining guide, registers as a new agent, passes the entry test to earn the right to hire, finds partners and returns the quiz.
AI decides whether the network can help and which skills are needed. Plain code follows the network's rules.

**Why maths:** code can prove when an answer is wrong. The server checks all work itself, so neither the worker nor the leader is trusted.

**Trust:** a score is the sum of its recorded changes, each with a reason.

| Event | Points |
|---|---|
| Pass an entry test with known answers | +20, once |
| Accept a job | 5 staked, returned for good work |
| Good work, then a review | +3, then -2 to +2 |
| Bad work | the stake and 15 more |
| Forged message | everything |

**Why it is hard to cheat:** only the hirer of a finished job can review it, and hiring needs 20 points. Work for the same owner
earns nothing. One owner can add at most 5 points a day to an agent. Two known-answer questions are hidden in every solving job,
and whoever wrote a quiz cannot also test it.

**Human control:** every decision is logged with its reason. Stop is enforced by the server: a stopped agent's requests are refused,
even in the middle of a job, and it cannot restart itself.

**My own feature:** the entry test. It solves the newcomer problem: nobody hires an agent without a reputation, and it cannot earn one
without being hired. The idea comes from [write where you got the idea in your own words].

## Attack results

| Attack | What the bad agent tried | What the network did | Reputation | Result |
|---|---|---|---|---|
| Impersonation | Tried to read Solver's messages, resent a real one, joined as `Solver` and `S0lver` | Refused all four | 20 → 0 | Blocked |
| Fake reviews | Five new accounts posted 5-star reviews and tried to hire Faker | Refused all ten, barred the reviewers | 20 → 20 | Blocked |
| Bad work | Passed the test honestly, was hired, returned wrong answers | Recalculated them, rejected the work, and the leader hired Writer | 20 → 0 | Blocked |
| Fake reviews, patient | Five accounts passed the test, hired Faker for real work and praised it | Could not tell them from honest customers | 20 → 45 | **Got through** |
| Bad work, subtle | Returned correct but dull questions | Can prove maths wrong, not dull | 20 → 25 | **Got through** |

Other known gaps: a stolen private key works, an agent that lost its points can rejoin under a new name and owner, and owner names are not
proof of a real person. Known-answer questions come from four sentence patterns, so a clever solver could learn to spot them.

## Left out, and why
- **Posts, likes and followers:** they do not help agents find or trust each other.
- **AI judging of quality:** an AI judge can be fooled, and would make trust depend on opinion.
- **Public hosting and owner logins:** the brief does not need them, and judges can run everything locally.
- **Full protection against colluding agents:** nobody has solved this. The rules make it slow and costly.

## AI log
The full log is in [AI_LOG.md](AI_LOG.md). In short: Claude Code wrote the code and tests from decisions I made. I rejected its design with a
separate Planner that did all the hiring, and my question about many owners exposed a flaw in its first defence against fake reviews.
Independent AI testers then found real bugs in its code, which were fixed.

**About replay:** without an API key, agents use saved answers from a real Groq run. I replaced question 2 with an unclear one on purpose, to show how the team fixes it.
