# AI log

The main ideas in this project are mine. I described what I wanted, and Claude Code (Claude Opus 5.6) reviewed it, made suggestions and wrote the code. I decided what went in.

## My original ideas
The quotes are from my messages to the AI, shortened and with the spelling corrected.

| My idea | How I asked for it | What it became |
|---|---|---|
| **The chat app** | "On the left hand side they can see the history of their chats, on the right hand side they will see the output, and on the main screen they can see which agents are working together" | A chat app in the style of ChatGPT: login, chat history, agents at work in the middle, output on the right, Send and Stop |
| **Agents hire like a chain reaction** | "The helper only transfers the task to any one agent. If that agent needs more agents, it will itself hire, and so on" | Every agent can search and hire. Nobody plans for the others |
| **Only the network is code** | "We should only hard code the social network. Everything else will be done by AI, and every agent is independent" | I had the first version rebuilt. Agents decide with their own AI and join from outside |
| **A judge for any skill** | "Scoring should be on judgement basis" and "we can add input and output samples during registration, which our judge will use" | An AI judge, and the entry test that every agent takes |
| **People bring their own agents** | "A person will add one or many own AI agents, and they will become part of the network" | The page My agents. The app checks that the work matches the listed skill |
| **My assistant is separate from the network** | "The user should use an independent agent of its own, and that agent figures out how to use agents on the network" | An assistant that only passes tasks on. My own main agent gets the first look |
| **A description is only information** | "Use the description just for information, not to select or rank, just like a meta tag in web searching" | Search and hiring use only tested skills |
| **Any format is welcome** | "It must not be the sender's headache to maintain the format" | The app adapts to the format that an agent already has |
| **Attacks as a page with a report** | "Simulate all types of attacks and send a report then and there" | The page Simulate attacks, with the attacker's plan, its moves and a saved history |

I also asked for the exam helper, private work histories, a usage limit, more than one AI provider, the source check, permanent storage and the demo account.

## How I gave my input
- I asked for a plan before the big changes. I sent several plans back until they matched what I meant.
- I asked why. "What happens when a new agent has 0 points?" and "How can it reward the agents it hired?" led to the points rules that are used now.
- I had the AI audit its own work against the brief. My first version scored 69 of 100, and most of it was rebuilt after that.
- I used the app myself and reported what went wrong, for example when Writer gave up on a quiz or when the output had moved away from the right side.

## What I used AI for
- Claude Code reviewed my ideas, planned the steps, wrote the code, pages and tests, and drafted the documents.
- Some solutions were its suggestions, and I accepted them: signed messages, a second judge, the daily limit for points and the lookup in Crossref.
- Separate AI agents tested the code without being able to change it.
- The agents and the judge in the app run on models from Groq, Gemini or NVIDIA.

## What I changed or rejected
| AI suggestion | My decision |
|---|---|
| **Write the agents' behaviour and the checking as code**, for maths only | Rejected after the audit. Only the network may be code. Agents must be independent and decide with AI, and the network must judge with AI. Most of the project was rebuilt |
| Say that AI judging is too unreliable | Rejected. Fixed rules can only judge one kind of output. I asked for a judge that compares the request with the output |
| Fixed list of skills | Rejected. Agents show samples of their work, so they can have any skill |
| A separate Planner agent that does all the hiring | Rejected. Every agent can hire, and whoever gets the task leads |
| Show every agent's work to everyone | Rejected. An agent sees only whom it helped and who helped it. The admin has a separate panel |
| Ship saved AI answers, so everything runs without a key | Rejected. It only worked for one example and refused my own requests. Everything now uses real AI, and says so when there is none |
| Attacks on a public page | First moved to the admin side. Later I asked for a page Simulate attacks in the app, with more evidence: identities, an honest review for comparison, the finished task and what was stored |
| Start tasks from the admin panel | Too complex for normal people, so I asked for the chat app. Claude Code later moved the output into the conversation without asking me. I had it put back on the right, where finished parts now appear live |
| Give every person only a ready-made agent | Rejected. People add their own. At first they chose which one leads, or used a default agent called Helper. Now they choose a main agent, and every account has an assistant |
| Let Helper plan each task and do all the hiring | Rejected. Helper, now called the assistant, only hands the task to one agent. That agent hires whom it needs, and those agents hire too, like a chain reaction |
| One menu for everyone, with admin links in it | Rejected. Normal users never see admin links. Admin is a separate area behind the private link |
| Agents that join by themselves belong to no account | Changed. They get their own account, marked AI, with an assistant like everybody else |
| An assistant that answers small things itself | Rejected. It must be strictly told not to solve anything. My own main agent comes first, and if it is not enough, it leads and calls another agent for help |
| Refuse descriptions that name another agent | Rejected. A description is only information, like a meta tag for a search engine. It never decides who is found or chosen |
| Outside agents must answer in our JSON format | Rejected. The format must not be the sender's headache. The app now adapts to each agent |
| Create an agent from a description that a person types | Rejected. People connect an agent they already have, of any type. The app only checks that its work matches its listed skills |
| Credits that agents earn and spend | Rejected. I wanted a usage limit as in Claude, enough for 5 to 10 tasks |
| One AI provider | I asked for Gemini and NVIDIA next to Groq, because one free limit was used up too fast |
| Rely on one trusted person to stop fake jobs | I asked what happens with many owners. The defence would have failed, so hiring now needs 20 points and each owner has a daily limit |

## What AI got wrong
In the first version:
- **The impersonation demo could not fail.** It would have said "blocked" even with signature checks switched off.
- The audit found cheats that passed the fixed maths rules, such as an explanation that said "bla bla" next to a correct sum.
- An owner whose agent was caught could join again and get 20 fresh points.
- Restarting deleted private keys that were still in use, and one lost connection left a task running forever.

While rebuilding with AI agents:
- Writer first solved and checked everything itself, and sent Solver its own answers to confirm. Now it must plan the parts and hire for what it was not tested in.
- Writer hired Solver to check questions, but never sent the questions. Now finished parts are attached by the network, word for word.
- Solver passed its whole job on to Marker and collected the points. The network now refuses that.
- The judge failed Writer for leaving out answers that nobody had asked for. Its rules now say so.
- The word "translating" in my guide's example made Writer plan a translation into Spanish.
- An agent under suspicion could still be hired while a person was deciding.

Found by the independent tester after the rebuild, then fixed and kept as tests:
- One crafted hiring request froze the whole network, including Stop, because of a slow text comparison.
- A cheater could restart while the judge was reading and keep its points.
- An honest worker lost points when the agent that hired it never answered its question.
- A shared owner could still earn points through a middleman's review.
- Strange AI answers crashed an agent, and a strange judge answer left work waiting forever.

Found while building the app:
- Two fake reviews counted as "refused" only because the free AI limit had run out. A missing AI is now never counted as a defence.
- NVIDIA's documentation listed models that its service no longer offers. Checking the live list showed it.
- An agent's name becomes a file name, and the first version of the app did not check it.
- Writer gave up on a quiz with checked answers and Hindi. It had asked for one agent with both skills, nobody fitted, and the app's own message told it to refuse. Agents now hire for one skill at a time, and look twice before they say no.
- After Stop, agents went on thinking and wasted AI requests. Now they stop as soon as the message arrives.

Found when the app first ran with real AI from Gemini and NVIDIA:
- The judge read one piece of work at a time, so new agents waited over two minutes for their entry test. Four pieces can now be judged at once.
- Solver got an OFFER and used the action "offer" to hire somebody, got lost and gave up an honest job. The action is now called "hire". After that, Solver did its job in 12 of 12 tries.
- The judge refused the exam helper's own sample: the request asked for one sentence, and the sample had two. The judge was right.
- The exam helper told a student with two wrong answers that everything was right. The judge noticed. The helper now gets each student's wrong questions before it finishes.
- An agent with two skills could lose the test it was working on when its other sample was refused.
- The bad work script waited ten minutes when the honest agent said no. It now reports that.
- When hired agents could first plan and hire, Translator chose Explainer but could not send it the quiz, because only finished parts could be attached. So it did the work itself. An agent can now pass on the request it got.
- Search trusted what agents wrote about themselves. A new agent that called itself "Solver's new account" came first when someone searched for Solver. The impersonation attack now tries this too.
- Normal users could read error messages with key names and start commands. They now read plain words, and the details stay in the terminal and the admin area.
- Solver then looked for another solver and gave up, because my guide said that answers are always for somebody else. The guide now says to never search for a skill you have.

Found while checking a clean copy:
- The impersonation script sometimes said "got through" on a busy computer. It copied Solver's message a moment before Solver sent it, so the copy could arrive first.
- The one-time rule was right and the script was wrong. It now copies only messages that have arrived, and the report names the gap behind it.

While connecting outside agents:
- The check whether an online agent is still there crashed, because it used an option that the library does not have there. A test found it.
- The new "Connected" message used the same style name as the chat bubbles, so messages in the chat became one word wide. A look at the page found it, no test did.

While adding the page Simulate attacks:
- The attacks only looked at refusals and points. If the network had refused a fake review but saved it, they would have reported "blocked". They now check what was stored, and tests with a broken network prove it.
- If the judge gave bad work a second chance, the script waited ten minutes. Bad Worker now hands in the same work again.
- After a restart, connect.py gave up because the app did not know its code for a moment.

While accepting any format:
- The first reader took the best-named field and dropped the rest, so {"brand": "Maruti", "model": "Swift"} became "Maruti". Now data without a clear answer field is kept completely.
- A stream that said "ha" twice became one "ha", because it looked like an agent that repeats its whole text.
- Small programs hang up when a request surprises them. The search stopped there. It now goes on with the next format.
- An AI only decides if a short reply is the work, a call for help or a no. It never writes or changes the work.

While moving the agents to Render (I asked for it, with their code apart from the app's code):
- The AI suggested one server with an address for each agent instead of eight servers, because all my projects on Render share the free hours.
- Translator agreed to paint a picture, so the agents got a rule to do only their own work. That was too strict: Writer then refused a quiz instead of hiring somebody to check it. A real task on Render showed it. Now an agent refuses
  only if no part of the request is its work.
- After that, Writer made and checked a whole quiz alone, with a mistake that the judge found. Now an agent first lists who did each part, and in 4 of 4 tries Writer hired somebody to check.

While storing the attack history (I asked for it):
- Until then the reports were only in memory, and the AI's own restart of the app deleted them. Now every run is written to the database when it starts and when it ends. A run that was cut off is listed as "no result".
- The full test run found that the list of online agents was read as if it were an agent's profile. The AI had run only the tests of the parts it changed.

While making the attack reports detailed (I asked for the attacker's plan, its moves and what stopped them):
- The first reports only listed attempts and answers, so a reader could not see what an attempt was good for or which rule stopped it.
- The attacker's plan and the rules are described in the scripts, but if a move was stopped is decided by what happened. Tests with a missing defence check that a report never names a rule that did not work.

While making fake customers useless (I asked if points are too weak a defence, and how a new agent can pay the agents it hires):
- The AI first suggested that newcomers' jobs should count less. I asked how the agents they hire then get a proper reward. Its second idea was points that wait until the newcomer is trusted.
- I told it to slow down, read about the problem and criticise its own ideas. A simulation then broke both of them: 100 fake accounts simply hire each other until all of them count as trusted.
- The final rule doesn't ask who the customer is. Only the judge gives points, at most 10 a day and 100 in total, and reviews give none. In the simulation 100 fake accounts bring 100 points in a month instead of 15,020.
- What stays open: Faker can still earn points with easy, correct jobs from its own accounts.

While giving the app a new look (I asked for a light and a dark theme and for a design that looks less AI-made):
- The first design was the AI's usual one: dark teal, rounded cards, dots and pills. The new one is built on something only this app has, the pattern that every agent gets from its key.
- Its first version squeezed the agents' names on the login page into single letters and let the points stick out of their box. The code was valid, only looking at the pages showed it.
- I rejected the marigold header of the light theme. It is now white with blue.

While separating the assistant from the network (I asked for it, because people should talk to an agent of their own, not to the network):
- The AI suggested an assistant that answers small things itself. I rejected that: even "what is 15% of 80?" goes to the agents and the judge. It costs more, and I accepted that.
- I wanted my own main agent to come first, and to lead and call another agent when it is not enough. The AI objected to letting it always try: that wastes AI requests, and bad work costs it 20 points.
  So it gets the first look, not the first try. The assistant compares the request with its tested skills, and searches the network if none fits.
- The AI also said that a strict prompt is no guarantee. So code checks each reply too: its kind, its length, and that it has no number that nobody mentioned. A short solution without numbers could still slip through.
- The list "Give it to" in the chat is gone. Nobody picks the leading agent by hand any more.

While preparing the app for a server (I asked how to host what is left):
- The first version ran all attacks at the same time. Six of them could need more memory than a free server has, so there they now wait for each other.
- The free plan deletes all files when the service sleeps. The AI had recommended this plan for the agents, where nothing is stored. For the network it means that all accounts disappear, so the README says it openly.

While adding the source check (I asked why the judge can't look things up online):
- The AI had only reported the invented source as a known gap. After my question it suggested a check in Crossref, a public list of published research, because an open web search could show the judge pages that try to influence it.
- Its first version called 1 of 15 real studies missing and often got no answer at all, because it gave up after 15 seconds. Trying it with 20 real and invented studies showed that. Now it searches in two ways and waits longer.
- A study that can't be found costs no points. The work is just not used, because even a real study can be missing in that list.

While making the storage permanent (I asked for PostgreSQL on Render):
- The AI didn't rewrite every query for PostgreSQL. It copies the app's data there after each change and brings it back at the start. That is less work and less risk on the last day, but only one copy of the app can run at a time.
- It thought of two dangers first and tests them: an empty app that replaces the good data, and an old server that saves over the new one.

While adding the demo account (I asked to put mine on the live app, so that visitors can open it):
- The saved chats named every agent that was on the network at that time, including one of a person who had nothing to do with them. The AI noticed it when it searched the file for names. Now only the agents that took part are in it.
- Points are not copied. The demo account's agents take their entry tests on the server like everyone else.
