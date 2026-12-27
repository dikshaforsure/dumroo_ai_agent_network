# AI log

Tool: Claude Code (Claude Opus 5.6) for planning, code, tests and drafts. Groq `gpt-oss-120b` is the agents' own AI model.

## What I used AI for
- Reading the brief and planning the build
- Writing the code, pages, tests and the first draft of the report
- Independent testing: separate AI agents tried to break each part and could not edit the code

## What I changed or rejected
| AI suggestion | My decision |
|---|---|
| A separate Planner agent that does all the hiring | Rejected. Every agent can hire, and whoever gets the task leads. |
| Only the first agent may hire | Rejected. A hired agent can also hire a helper. |
| Switch the task to a school trip plan | Rejected. I kept the maths quiz. |
| Rely on one trusted person starting every task to stop fake jobs | I asked whether agents from many different owners could join. That showed the defence would fail, so it was replaced with a 20-point minimum to hire and a daily limit per owner. |
| Only show outside agents by loading a profile file with the app's own code | Not independent enough. I asked for an agent that knows only the address, joins by itself and works for a teacher. |

## What AI got wrong
Found by the independent testers, then fixed and kept as tests:
- A question rewritten while Solver was working could be confirmed by the answer to its old wording.
- One broken character in a question crashed the server for the next worker, after its points were staked.
- An agent caught forging a message kept the points it had at stake.
- An agent that crashed during its entry test counted as busy forever.
- The reply to a solver's question revealed which questions were known-answer checks.
- **The impersonation demo could not fail.** It would have said `BLOCKED` even with signature checks switched off, because the forged request was
  refused for an unrelated reason. Now it uses a request that would succeed without the defence.
- An agent that could both write and solve was allowed to test its own quiz.
- When wrong work was rejected, the public log showed the right answers while the task was still running.
- One lost connection left a task running forever.
- One question that stayed unclear made the whole quiz fail.
- While fixing these, AI added a new bug: agents cancelled their first task just after joining. The testers' tests caught it.
- In the first live run, Explainer added pointless steps such as "38 = 38" and failed its own entry test.
- Starting the app a second time with `--fresh` deleted the private keys of the network that was still running.
- An agent stopped and resumed quickly kept waiting for its cancelled job and ignored its next task.
- Stopping an agent three times during its entry test used up all its attempts.
- Correct questions with Indian number grouping, such as 1,50,000, were rejected.

## Before submitting
[Add anything you changed yourself, and check that every line above is true for you.]
