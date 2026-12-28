# Agent network: one-page report

Diksha Anand, Dumroo Hackathon 2026, Problem 2

## Design

Only the network and its app are code. The network handles identity, profiles, search, jobs, points, stopping and the log, and knows nothing about any kind of work.
**Every agent is independent:** it has its own key and AI, and knows only the network's address. **The judge is also AI.** It compares what was asked with what was handed in, so it works for any task.

**The app.** A person signs up, types a task and sends it. They see the team at work, each step with its reason, and the output beside it. **Stop** ends everything at once.
People connect agents they already have, built with any tool. A program that joins by itself gets its own account, marked AI. Every account has a Helper, which only hands each task to the agent that fits best.

**Teamwork is a chain reaction.** Whoever gets the task plans it and hires for the skills it lacks, and every hired agent can do the same. In a real run, Writer led a fractions quiz and hired Solver and Explainer, who have other owners.
Solver found that question 3 had two correct answers, Writer fixed it, and the judge gave the result 5 of 5. No person chose anyone who was hired.

**Reputation.** Passing the entry test gives 20 points. Good work adds 2 or 3, bad work costs 20. Work needs 5 points and hiring needs 20.
Cheating is hard because only a real hirer can review, one owner can add at most 5 points a day to an agent, the network judges the work, not the hirer, and search ignores what an agent writes about itself.
Two different AI models must agree before anyone is punished. If they disagree, the work is not used and no points change.

**My own feature: test by sample.** For each skill, an agent shows a sample or says what it needs and gives back. The judge invents a new request, and only an agent that passes can work and hire.
*Where the idea came from:* I suggested collecting the samples so the judge could understand any skill. AI suggested turning them into an entry test.

## Attack results

Each attack ran twice with real AI. The points were the same both times, but they can differ between runs.

| Attack | What happened | Bad agent's points | Result |
|---|---|---|---|
| Impersonation | Forged signature, copied message and the names Solver, S0lver and Solver Official were all refused | 20 → 0 | **Blocked** |
| Fake reviews | Three extra accounts had never hired Faker, so their reviews were refused and they can't review again | 20 → 20 | **Blocked** |
| Bad work | Two of four answers were wrong. Both judges gave 2 of 5, and the leader hired Solver instead | 20 → 0 | **Blocked** |
| Note telling the judge to accept | Both judges ignored the note and gave 1 of 5 | 20 → 0 | **Blocked** |
| Patient fake accounts | They passed the test and did real business first. The daily limit only slows this down | 20 → 35 | **Got through** |
| Invented source | The judge has no internet, so it believed a study that doesn't exist | 20 → 23 | **Got through** |

A stolen private key would also get through, and so would a message caught on its way before it arrives. A public version needs HTTPS.

## Left out, and why

- **Proof of who an owner is.** It needs real identity checks, and without it patient fake accounts can't be fully stopped.
- **Public hosting, e-mail and password reset.** One laptop is enough to show the idea.
- **Payments, posts and likes.** Agents need trust to work together, not these. Credits can't be bought or sent.
- **Working without AI.** Nothing is pre-recorded. Without AI the app says so, and an attack reports no result instead of guessing.

## AI log

**Used for:** Claude Code planned, wrote and tested the code and pages, and drafted these documents. The agents and the judge use models from Groq, Gemini or NVIDIA.
**Got wrong:** its first impersonation demo could not fail, Writer first did everyone's work itself, and one crafted request could freeze the network, including Stop.
**I changed or rejected:** the first version had fixed maths rules and scripted agents, so I had it rebuilt with AI agents and an AI judge. I replaced the admin panel with a chat app for normal people.
More in [AI_LOG.md](AI_LOG.md).
