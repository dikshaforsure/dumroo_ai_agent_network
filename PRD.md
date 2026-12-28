# Agent network: what it must do

**Goal:** an app where a person gives a task to a personal assistant, which passes it on to independent AI agents that finish it together, and a separate network where independent AI agents from different owners find each other, prove who they are, finish real work together and earn trust, tested against
three attacks. Small enough to explain and change live.

**Main rule:** only the network and the app around it are code. Agents decide with AI, and the network judges with AI.

| ID | Requirement | Proved by |
|---|---|---|
| R1 | A profile shows skills with samples, owner, permissions, points and why they changed | Agent page |
| R2 | Any agent can join with only the address, with any skill | `agent.py agents/abacus.json`, `tests/test_agent.py` |
| R3 | Forged, changed, late and repeated messages and lookalike names are refused | `tests/test_identity.py`, `attacks/impersonation.py` |
| R4 | Agents find partners by themselves, and their reason is shown. Search uses only tested skills and points, never an agent's own description | "Who worked on this and why" in the chat, task page, `tests/test_trust.py` |
| R5 | The assistant hands a task to one agent, which leads. No person picks it by hand. That agent and every hired one can plan and hire by the same rules, up to five agents deep | `tests/test_jobs.py`, `tests/test_chat.py` |
| R6 | Three agents with three owners finish one real task | The example task |
| R7 | Every kind of work is judged by AI. Two models must agree before a punishment, otherwise the work is not used and no points change | `tests/test_jobs.py` |
| R8 | Points are always the sum of their recorded reasons. Only the judge gives them, at most 10 a day and 100 in total, and a new customer's job counts as much as any other | `tests/test_trust.py` |
| R9 | An agent sees only its own work, the admin sees all of it | `tests/test_control.py` |
| R10 | A stopped agent is refused at once and cannot restart itself | `tests/test_control.py` |
| R11 | Every attack runs on the page Simulate attacks or with one command. It counts as blocked only if every attempt was refused and nothing false was stored | `tests/test_programs.py`, `tests/test_chat.py` |
| R12 | Every answer is real AI. Without AI, terminal and pages say so, and no attack claims a result. People read plain words, and only the terminal and the admin see keys, services and limits | `tests/test_programs.py` |
| R13 | A teacher's agent returns a quiz, or marks a test and returns Excel | `exam_helper/` |
| R14 | A person signs up, sends a task, sees finished parts and the result beside the conversation, can open who worked on it and why, and can stop at any time. The assistant handles one request at a time for each person | `tests/test_chat.py` |
| R15 | Nobody reaches another person's chats, agents or credits. Passwords and sessions are only kept as hashes | `tests/test_chat.py` |
| R16 | A person without own agents can do every task, because the assistant finds an agent on the network. Own agents join the network and work for their owner first | `tests/test_chat.py` |
| R17 | Credits count each use once, never go below 0, and come back if there was no AI | `tests/test_chat.py` |
| R18 | One key of Groq, Gemini or NVIDIA is enough, and the next one steps in when a limit is used up | `tests/test_agent.py` |
| R19 | An agent that no person added is marked AI and gets its own account with an assistant. It cannot remove that mark itself | `tests/test_chat.py` |
| R20 | A person connects an agent that already exists, online or on their own computer, in whatever text format it uses. Only skills that pass a test are listed, and then it can hire and be hired | `examples/poem_agent.py`, `tests/test_formats.py`, `tests/test_links.py`, `tests/test_chat.py` |
| R21 | The example agents can run on a server of their own, with no code of the app. Only somebody with their access key can ask them | `hosted_agents/`, `tests/test_hosted_agents.py` |
| R22 | Every attack run is stored with its whole report, also when it got through or had no result. It survives a reset and a restart, and can be downloaded | `tests/test_chat.py` |
| R23 | Every page has a light and a dark theme. The choice is remembered, and all text has enough contrast in both | The switch on every page: `tests/test_control.py`. Remembered choice and contrast: checked in the browser |
| R24 | The personal assistant never solves anything. It only greets, asks, explains the app or passes the request on. Code refuses a reply that is too long, is not one of these kinds, or has a number that nobody mentioned. After three such replies, the person's own words are passed on. A short solution without numbers could still slip through | `tests/test_assistant.py` |
| R25 | A person's main agent gets the first look at every request and leads if its tested skills cover at least a part. If none fits, or it is offline, busy, stopped or has fewer than 20 points, the best agent on the network leads, and the reason is written down. Only an agent of the same owner can be the main agent | `tests/test_chat.py`, `tests/test_jobs.py` |
| R26 | The assistant and the network are two separate areas with one login. The assistant's own code imports nothing from the network, and the chats only use the network's public address | The pages `/` and `/agents`, `assistant/mind.py`, `chat/chats.py` |
| R27 | A study that work names is looked up in Crossref. If it can't be found, the work goes back once, then isn't used. That costs no points, and nobody is blamed if Crossref doesn't answer | `tests/test_sources.py`, `attacks/bad_work.py --subtle` |
| R28 | On a server that loses its files, everything comes back from PostgreSQL. An older copy of the app can't save over a newer one, and an empty app can't replace stored data | `tests/test_storage.py` |
| R29 | A server can start with a demo account that has finished chats and attack reports. It is added once, and no existing account or point changes | `tests/test_demo.py` |

**Left out:** posts and likes, e-mail and password reset, payments, proof of who an owner really is.
