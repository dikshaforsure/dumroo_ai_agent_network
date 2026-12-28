// The app for people: login, chat, my agents and usage. Needs common.js.
"use strict";

const WORKING = ["reading", "running"];
const IDEAS = [
  "Make a quiz with 5 questions about fractions for class 6, with an answer key",
  "Write a polite letter to my landlord about a leaking tap, in Hindi and English",
  "Plan a one-day trip to Jaipur for four people and check the plan for mistakes",
];
const here = document.body.dataset.page;
const number = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;
const until = (seconds) => new Date(seconds * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" });

/** Replace something only if its data changed, so opened details, focus and scroll position stay. */
const drawn = new Map();
function draw(node, data, make) {
  const text = JSON.stringify(data);
  if (drawn.get(node) === text) return;
  drawn.set(node, text);
  const opened = new Set([...node.querySelectorAll("details[open]")].map((d) => d.dataset.open));
  const focused = node.contains(document.activeElement) ? document.activeElement.dataset.key : "";
  node.replaceChildren(...[make(data)].flat().filter(Boolean));
  for (const details of node.querySelectorAll("details")) details.open = opened.has(details.dataset.open);
  if (focused) focusKey(focused);
}

async function busy(button, work) {
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  notify("");
  try {
    return await work();
  } catch (error) {
    if (error.status === 401 && !$("entry")) location.href = "/login";
    notify(error.message);
    return null;
  } finally {
    button.disabled = false;
    button.removeAttribute("aria-busy");
  }
}

// ---- The team, as a tree of who hired whom ----

function member(agent) {
  const working = ["running", "offered", "fix", "judging"].includes(agent.state);
  const whose = agent.mine ? "Yours" : `Owned by ${agent.owner}`;
  return el("div", { class: `member ${working ? "working" : ""}` }, mark(agent.id), el("div", {}, el("strong", {}, agent.name), " ", aiTag(agent),
    el("p", {}, [whose, agent.role, agent.points === undefined ? "" : number(agent.points, "point")].filter(Boolean).join(", "))), badge(agent.state, agent.doing));
}

function teamTree(team) {
  const branch = (agent) => {
    const hired = team.filter((other) => !other.lead && other.hired_by === agent.name && other !== agent);
    return [member(agent), hired.length ? el("ul", {}, ...hired.map((other) => el("li", {}, ...branch(other)))) : null];
  };
  return el("div", { class: "team" }, ...branch(team.find((agent) => agent.lead)).filter(Boolean));
}

// ---- Login and sign up ----

if ($("entry")) {
  const ME = "Your assistant";
  const people = [[ME, "8c1f5e0a93b7d2f1642e", "", true, "running", "Waiting for Writer"], ["Writer", "d3a91b07fc5e281d4c93", ME, false, "offered", "Waiting for Translator", "Meera"],
    ["Translator", "3b7f02e9d15ac84f7b11", "Writer", false, "offered", "Waiting for Checker", "Ravi"], ["Checker", "f15b3d907ae1c2845d02", "Translator", false, "judging", "Being checked", "Chen"]];
  $("scene").append(teamTree(people.map(([name, id, hired_by, lead, state, doing, owner]) => ({ name, id, hired_by, lead, mine: lead, role: lead ? "handed the task over" : hired_by === ME ? "leads the task" : "", owner, state, doing }))));
  $("entry").addEventListener("submit", (event) => {
    event.preventDefault();
    busy(event.submitter || $("entry").querySelector("button"), async () => {
      await call(`/api/${here}`, { username: $("username").value.trim(), password: $("password").value });
      location.href = "/";
    });
  });
}

// ---- The sidebar of the assistant ----

function drawChats(chats) {
  const chosen = Number(param("chat"));
  if (!chats.length) return el("li", { class: "empty" }, "Your chats appear here.");
  return chats.map((chat) => el("li", {}, el("a", { class: "item", href: `/?chat=${chat.id}`, "data-key": `chat${chat.id}`, title: chat.title, ...(chat.id === chosen ? { "aria-current": "page" } : {}) },
    el("span", {}, chat.title), chat.working ? el("span", { class: "dot" }, el("span", { class: "hidden" }, "Working")) : null)));
}

/** On narrow screens the sidebar slides in. */
function slide(open) {
  $("side").classList.toggle("open", open);
  $("open-side").setAttribute("aria-expanded", String(open));
  $("shade").hidden = !open;
  if (open) $("side").querySelector("a").focus();
  else if ($("side").contains(document.activeElement)) $("open-side").focus();
}

if (document.body.classList.contains("app")) {
  $("open-side").addEventListener("click", () => slide(true));
  $("shade").addEventListener("click", () => slide(false));
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") slide(false); });
}

// ---- Chat ----

let me = null;
let chat = null;
let shownEnd = 0;  // the newest entry that was shown with its end
const turns = new Map();

const chatId = () => Number(param("chat")) || null;
const lastEntry = () => chat?.entries.at(-1);
const isWorking = () => WORKING.includes(lastEntry()?.status);
const assistant = () => me.agents.find((agent) => agent.helper);
const mainAgent = () => me.agents.find((agent) => agent.main);

/** Simple formatting that AI models use: headings, lists and bold. Everything else stays as it was written. */
function prose(text) {
  const bold = (line) => line.split(/\*\*(.+?)\*\*/g).map((part, at) => (at % 2 ? el("strong", {}, part) : part));
  const blocks = [];
  for (const line of text.replaceAll("\r", "").split("\n")) {
    const heading = line.match(/^#{1,6}\s+(.*)/);
    const point = line.match(/^[-*•]\s+(.*)/);
    const before = blocks.at(-1);
    if (heading) blocks.push(el("h3", {}, ...bold(heading[1])));
    else if (point && before?.tagName === "UL") before.append(el("li", {}, ...bold(point[1])));
    else if (point) blocks.push(el("ul", {}, el("li", {}, ...bold(point[1]))));
    else if (!line.trim()) blocks.push(null);
    else if (before?.tagName === "P") before.append("\n", ...bold(line));
    else blocks.push(el("p", {}, ...bold(line)));
  }
  return el("div", { class: "prose" }, ...blocks.filter(Boolean));
}

const now = (text) => el("p", { class: "now" }, text);
const step = (one) => [el("strong", {}, one.text), one.reason ? muted(one.reason) : null];
const stepList = (steps) => el("ol", { class: "list timeline" }, ...steps.map((one) => el("li", { class: ["blocked", "rejected"].includes(one.kind) ? "alarm" : "" }, ...step(one).filter(Boolean))));

/** Details that belong to one entry. They stay open when the entry is drawn again, also when its work has ended. */
const fold = (entry, title, ...inside) => el("details", { class: "story", "data-open": `more${entry.id}` }, el("summary", { "data-key": `more${entry.id}` }, title), ...inside);

/** Who leads the work. Until the assistant has chosen somebody, it is still looking. */
function whoLeads(team) {
  const leader = team.find((agent) => !agent.lead && agent.role === "leads the task");
  if (!leader) return "Your assistant is looking for the right agent";
  return leader.mine ? `Your agent ${leader.name} leads this` : `${leader.name}, owned by ${leader.owner}, leads this`;
}

function atWork(entry) {
  if (!entry.team.length) return [now("Your assistant is passing your request on")];
  const newest = entry.steps.at(-1);
  return [now(whoLeads(entry.team)), teamTree(entry.team), newest ? el("div", { class: "latest" }, ...step(newest)) : null,
    fold(entry, `All ${number(entry.steps.length, "step")}`, stepList(entry.steps))];
}

function copyButton(entry) {
  const button = el("button", { class: "button small", "data-key": `copy${entry.id}` }, icon("copy"), el("span", {}, "Copy"));
  button.addEventListener("click", () => copyText(button, entry.result));
  return button;
}

function saveButton(entry) {
  const name = entry.text.replace(/[^\p{L}\p{M}\p{N}]+/gu, " ").trim().slice(0, 40) || "result";
  const button = el("button", { class: "button small", "data-key": `save${entry.id}` }, icon("download"), "Download");
  button.addEventListener("click", () => {
    const link = el("a", { href: URL.createObjectURL(new Blob([entry.result], { type: "text/plain;charset=utf-8" })), download: `${name}.txt` });
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  });
  return button;
}

function againButton(entry) {
  const button = el("button", { class: "button small", "data-key": `again${entry.id}` }, "Edit and send again");
  button.addEventListener("click", () => { $("text").value = entry.text; $("text").focus(); });
  return button;
}

const partList = (parts) => el("ol", { class: "steps" }, ...parts.map((part) => el("li", { class: part.work ? "done" : "" }, el("p", {}, part.part),
  part.by ? muted(`${part.work ? "Done" : "To do"} by ${part.by}`) : null, part.work ? longText("Read this part", part.work) : null)));

const spent = (used) => el("ul", { class: "spent" }, ...used.items.map((item) => el("li", {}, el("span", {}, item.words), el("span", {}, String(item.credits)))));

function whoAndWhy(entry) {
  return fold(entry, "Who worked on this and why", teamTree(entry.team), el("h3", {}, "What happened"), stepList(entry.steps),
    ...(entry.parts.length ? [el("h3", {}, "Parts of the work"), partList(entry.parts)] : []), el("h3", {}, `${number(entry.used.total, "credit")} used`), spent(entry.used));
}

/** What the assistant says at the end, the result as the agents made it, and how it came about. */
function ended(entry) {
  const saved = entry.result ? [] : entry.parts.filter((part) => part.work);
  return [el("p", { class: "says" }, entry.says || `${entry.reply}.`),
    entry.result ? el("div", { class: "work" }, prose(entry.result)) : null,
    ...(saved.length ? [el("h3", {}, "These parts were finished"), partList(saved)] : []),
    el("div", { class: "row" }, ...(entry.result ? [copyButton(entry), saveButton(entry)] : []), entry.status === "done" ? null : againButton(entry)),
    entry.verdict?.score ? verdict(entry.verdict, "The judge") : null, entry.team.length ? whoAndWhy(entry) : null];
}

/** The newest work of this chat, beside the conversation on wide screens. Finished parts appear while the agents still work. */
function drawOutput(entry) {
  const ready = entry.parts.filter((part) => part.work).length;
  const working = WORKING.includes(entry.status);
  const state = entry.result ? "" : entry.parts.length ? `${ready} of ${number(entry.parts.length, "part")} finished` : working ? "Finished parts appear here while the agents work." : "There is no finished work.";
  return [el("div", { class: "head" }, el("h2", {}, "Output"), ...(entry.result ? [copyButton(entry), saveButton(entry)] : [])),
    el("div", { class: "body" }, state ? (working ? now(state) : muted(state)) : null, entry.result ? prose(entry.result)
      : el("ol", { class: "parts" }, ...entry.parts.map((part) => el("li", {}, el("h3", {}, part.part), part.by ? muted(`${part.work ? "Done" : "To do"} by ${part.by}`) : null, part.work ? prose(part.work) : null))))];
}

function answer(entry) {
  if (entry.status === "reading") return [now("Your assistant is reading your message")];
  if (entry.status === "replied") return [el("p", { class: "says" }, entry.reply)];
  return entry.status === "running" ? atWork(entry) : ended(entry);
}

function drawTurn(entry) {
  return [el("p", { class: "said" }, entry.text), el("div", { class: "answer" }, el("span", { class: "face", "aria-hidden": "true" }, icon("chat")), el("div", {}, ...answer(entry).filter(Boolean)))];
}

/** Why this agent cannot lead right now, for a sentence that starts with its name. Or an empty text. */
function cannotLead(agent) {
  const { hire } = agent.needs;
  if (agent.points < hire) return agent.verified.length ? `has fewer than ${hire} points` : agent.note ? "is not tested yet" : "is taking its entry test";
  if (agent.paused) return "is paused";
  if (agent.status !== "active") return "is stopped";
  if (!agent.online) return "is offline";
  return agent.busy ? "is busy" : "";
}

/** Why nothing can be sent right now, or an empty text. */
function notReady() {
  const { left, filled_up } = me.credits;
  if (left < 5) return `You have ${number(left, "credit")} left, and a task needs 5. They are filled up again ${until(filled_up)}.`;
  if (me.chats.some((chat) => chat.working)) return "Your assistant is working on another request. Wait for it, or stop it in its chat.";
  const why = cannotLead(assistant());
  if (!why) return "";
  return `Your assistant ${why}. ${assistant().note ? `${assistant().note}.` : "You can send a request as soon as it is ready."}`;
}

function drawComposer() {
  const working = isWorking();
  const note = working ? "" : notReady();
  $("not-ready").hidden = !note;
  if ($("not-ready").textContent !== note) $("not-ready").textContent = note;
  $("send").hidden = working;
  $("stop").hidden = !working;
  if ($("send").getAttribute("aria-busy") !== "true") $("send").disabled = Boolean(note) || Boolean(me.ai);
}

/** Who gets the first look at a request. */
function drawFirstLook(main) {
  if (!main) return ["You have no agent of your own yet, so I search the whole network. ", el("a", { href: "/my-agents#add" }, "Add your agent")];
  const name = el("strong", {}, main.name);
  return main.why ? [name, `, your main agent, ${main.why}, so I search the network.`] : [name, ", your main agent, gets the first look. If it doesn't fit, I search the network."];
}

/** Follow the newest text, but show a finished answer from its start. */
function keepInView(scroll, atEnd) {
  const last = lastEntry();
  if (!last || last.id === shownEnd) return;
  if (!isWorking()) shownEnd = last.id;
  if (!atEnd) return;
  if (isWorking()) scroll.scrollTop = scroll.scrollHeight;
  else turns.get(last.id).querySelector(".answer").scrollIntoView();
}

function drawChat() {
  const scroll = $("talk");
  const atEnd = scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 80;
  const title = chat ? chat.title : "New chat";
  document.title = `${title} - My assistant`;
  $("bar-title").textContent = title;
  $("welcome").hidden = Boolean(chatId());
  const main = mainAgent();
  draw($("first-look"), main ? { name: main.name, why: cannotLead(main) } : null, drawFirstLook);
  for (const entry of chat?.entries || []) {
    if (!turns.has(entry.id)) {
      turns.set(entry.id, el("article", { class: "turn" }));
      $("entries").append(turns.get(entry.id));
    }
    draw(turns.get(entry.id), entry, drawTurn);
  }
  const beside = chat?.entries.findLast((entry) => WORKING.includes(entry.status) || entry.team.length);
  $("output").hidden = !beside;
  for (const [id, turn] of turns) turn.classList.toggle("beside", id === beside?.id);
  if (beside) draw($("output"), beside, drawOutput);
  drawComposer();
  const last = lastEntry();
  const said = !last ? "" : last.says || last.reply || (last.team.length ? whoLeads(last.team) : "");
  if ($("live").textContent !== said) $("live").textContent = said;
  keepInView(scroll, atEnd);
}

/** On a phone this would open the keyboard over the page. */
const startTyping = () => { if (matchMedia("(min-width: 761px)").matches) $("text").focus(); };

async function send(event) {
  event.preventDefault();
  const text = $("text").value.trim();
  if (!text || $("send").hidden || $("send").disabled) return $("text").focus();
  await busy($("send"), async () => {
    const reply = await call("/api/chats", { text, chat: chatId() });
    $("text").value = "";
    if (!chatId()) history.replaceState(null, "", `/?chat=${reply.chat}`);
    await refresh();
    $("talk").scrollTop = $("talk").scrollHeight;
  });
  startTyping();
}

// ---- My agents and usage ----

const RETRY = "Change it or your agent, then test it again.";

/** One line for each skill, with the reason if its test failed. */
const skillLine = (agent) => ({ skill, state, why, time }) => el("li", { class: state }, icon(state === "passed" ? "check" : state === "failed" ? "cross" : "info"),
  el("div", {}, el("strong", {}, skill), ` ${{ passed: "Passed its test", failed: `Did not pass its test${time ? ` on ${until(time)}` : ""}`, testing: agent.online ? "Is being tested" : "Will be tested when your agent is reachable" }[state]}`, state === "failed" ? el("p", {}, `${why.replace(/\.$/, "")}. ${RETRY}`) : null));

function agentStatus(agent, failed) {
  if (agent.status === "stopped") return badge("stopped");
  if (agent.paused) return badge("", "Paused");
  if (agent.online && !agent.verified.length && !failed) return badge("running", "Taking its test");
  return agent.busy ? badge("running", "Working") : badge(agent.online ? "online" : "offline");
}

/** What the person can do with one of their agents. One that runs elsewhere is changed where it runs. */
function agentButtons(agent, failed) {
  const act = (text, work, label = text) => {
    const button = el("button", { class: "button small", "data-key": `${text}${agent.id}`, "aria-label": `${label} ${agent.name}` }, text);
    button.addEventListener("click", () => busy(button, work));
    return button;
  };
  const change = (what, given, done) => async () => {
    await call(`/api/my-agents/${agent.id}/${what}`, given);
    await refresh();
    notify(done, "good");
  };
  const main = agent.main ? null : act("Make main agent", change("main", {}, `${agent.name} is your main agent now. It gets the first look at your requests.`), "Make this your main agent:");
  if (agent.elsewhere) return [main];
  return [main, failed && !agent.paused ? act("Test again", change("test", {}, `${agent.name} is being tested again.`), "Test again:") : null,
    agent.paused ? null : act("Edit", async () => startEditing(agent)),
    agent.paused ? act("Resume", change("pause", { paused: false }, `${agent.name} is starting again.`)) : act("Pause", change("pause", { paused: true }, `${agent.name} is paused. Nobody can hire it now.`))];
}

/** Why nobody can reach an agent, or why it is not tested. */
function agentNote(agent, connected) {
  if (!connected) return agent.note;
  if (agent.paused || agent.online) return "";
  return agent.link.where === "home" ? "Not reachable. Start connect.py on your computer again, with the command under Edit." : "Not reachable. Check that it is running at its web address.";
}

const skillTag = (agent) => ({ name }) => {
  const passed = agent.verified.includes(name);
  return el("span", { class: "tested" }, passed ? icon("check") : null, `${name}${passed ? "" : " (not tested yet)"}`);
};

function firstLook(agent) {
  const why = cannotLead(agent);
  return why ? `It ${why}, so your assistant searches the network for now.` : "It gets the first look at your requests.";
}

function drawMine(agent) {
  const connected = !agent.helper && !agent.elsewhere;  // It was added with the form on this page.
  const failed = connected ? agent.tests.some((test) => test.state === "failed") : Boolean(agent.note);
  const note = agentNote(agent, connected);
  const buttons = agent.helper ? [] : agentButtons(agent, failed).filter(Boolean);
  return el("li", {}, el("div", { class: "who" }, mark(agent.id), el("div", {}, el("a", { class: "name", href: `/agent?id=${agent.id}`, "data-key": agent.id }, agent.helper ? "Assistant" : agent.name), agent.main ? el("span", { class: "main-tag" }, "Main agent") : null,
    muted(agent.helper ? "Passes your requests to the right agent. It does no work itself and can't be hired." : agent.about), agent.main ? muted(firstLook(agent)) : null)), trust(agent),
    el("div", { class: "more" }, el("div", { class: "row" }, agentStatus(agent, failed), ...(agent.elsewhere ? agent.skills.map(skillTag(agent)) : []),
      agent.elsewhere ? el("span", { class: "tested" }, "Runs by itself") : null, agent.jobs_done ? el("span", { class: "tested" }, `${number(agent.jobs_done, "job")} finished for others`) : null),
      connected ? el("ul", { class: "tests" }, ...agent.tests.map(skillLine(agent))) : null, note ? el("p", { class: "note" }, note) : null, buttons.length ? el("div", { class: "row" }, ...buttons) : null));
}

function addSkill(given) {
  const form = $("skill").content.cloneNode(true).firstElementChild;
  if (given) for (const [field, value] of [["skill", given.name], ["does", given.does]]) form.querySelector(`[name=${field}]`).value = value;
  form.querySelector("[data-remove]").addEventListener("click", () => { form.remove(); countSkills(); $("more-skills").focus(); });
  $("skills").append(form);
  countSkills();
  return form;
}

function countSkills() {
  const all = [...$("skills").children];
  all.forEach((form, at) => {
    form.querySelector("legend").textContent = all.length > 1 ? `Skill ${at + 1}` : "Its skill";
    form.querySelector("[data-remove]").hidden = all.length === 1;
  });
  $("more-skills").hidden = all.length >= 3;
}

let editing = null;  // the agent that the form changes, or null for a new one
let connector = null;  // what connect.py needs for a new agent

const where = () => document.querySelector("[name=where]:checked").value;

function drawWhere() {
  const home = where() === "home";
  $("online").hidden = home;
  $("home").hidden = !home;
  $("address").required = !home;
  $("said").hidden = true;
  if (home) drawCommand();
}

/** The command for connect.py. Its code is made when it is first needed. */
async function drawCommand() {
  try {
    if (!connector) connector = await call("/api/my-agents/code", {});
  } catch (error) { return notify(error.message); }
  const code = editing?.link.code || connector.code;
  $("command").textContent = `python connect.py ${$("local").value.trim() || "http://localhost:5000"} --code ${code} --network ${connector.network}`;
}

const connection = () => ({ where: where(), address: $("address").value.trim(), key: $("key").value.trim(), header: $("header").value.trim() });

function clearForm() {
  editing = null;
  $("add").reset();
  $("skills").replaceChildren();
  $("format").open = false;
  addSkill();
  $("form-title").textContent = "Add an agent";
  $("form-lead").textContent = "Connect an agent that you already have. It can be built with any tool, and it keeps running where it runs now.";
  $("save").textContent = "Add agent";
  $("name-field").hidden = false;
  $("cancel").hidden = true;
  $("name").disabled = false;
  drawWhere();
}

function startEditing(agent) {
  clearForm();
  editing = agent;
  const { link } = agent;
  document.querySelector(`[name=where][value=${link.where}]`).checked = true;
  $("address").value = link.address || "";
  $("key").placeholder = link.has_key ? "Saved. Type a new one to replace it" : "";
  $("header").value = link.header || "";
  $("format").open = Boolean(link.header);
  $("about").value = agent.about;
  $("skills").replaceChildren();
  agent.skills.forEach(addSkill);
  $("form-title").textContent = `Edit ${agent.name}`;
  $("form-lead").textContent = "New and changed skills are tested again. With another address, all of them are.";
  $("save").textContent = "Save changes";
  $("name-field").hidden = true;
  $("name").disabled = true;  // A hidden field must not stop the form.
  $("cancel").hidden = false;
  drawWhere();
  $("add-panel").scrollIntoView();
  $("form-title").tabIndex = -1;
  $("form-title").focus({ preventScroll: true });
}

if (here === "my_agents") {
  clearForm();
  for (const choice of document.querySelectorAll("[name=where]")) choice.addEventListener("change", drawWhere);
  $("local").addEventListener("input", drawCommand);
  $("copy-command").addEventListener("click", () => copyText($("copy-command"), $("command").textContent));
  $("cancel").addEventListener("click", () => { clearForm(); $("add-panel").scrollIntoView(); });
  $("more-skills").addEventListener("click", () => addSkill().querySelector("input").focus());
  $("check").addEventListener("click", () => {
    if (where() === "online" && !$("address").reportValidity()) return;
    $("said").hidden = true;
    busy($("check"), async () => {
      const { said } = await call("/api/my-agents/check", { link: connection(), agent: editing?.id || "" });
      $("said").replaceChildren(icon("check"), el("span", {}, el("strong", {}, "Connected. "), `It said: ${said}`));
      $("said").hidden = false;
      notify("");
    });
  });
  $("add").addEventListener("submit", (event) => {
    event.preventDefault();
    busy($("save"), async () => {
      const skills = [...$("skills").children].map((form) => ({ name: form.querySelector("[name=skill]").value.trim(), does: form.querySelector("[name=does]").value.trim() }));
      const given = { about: $("about").value.trim(), skills, link: connection() };
      const name = editing ? editing.name : $("name").value.trim();
      await call(editing ? `/api/my-agents/${editing.id}/change` : "/api/my-agents", editing ? given : { ...given, name });
      notify(editing ? `${name} is saved.` : `${name} has joined the network. The judge is testing its skills.`, "good");
      connector = null;
      clearForm();
      await refresh();
      window.scrollTo({ top: 0 });
    });
  });
  $("show-code").addEventListener("click", (event) => busy(event.currentTarget, async () => {
    const { code, network } = await call("/api/owner-code");
    const text = `$env:OWNER_CODE="${code}"\npython agent.py my_agent.json --network ${network}`;
    const copy = el("button", { class: "button small" }, icon("copy"), el("span", {}, "Copy"));
    copy.addEventListener("click", () => copyText(copy, text));
    $("code").replaceChildren(el("div", { class: "command block" }, el("code", {}, text), copy), muted("These commands are for PowerShell. Keep the code to yourself: whoever has it can add agents in your name."));
    $("code").hidden = false;
    $("show-code").hidden = true;
  }));
}

function drawBalance({ left, full, filled_up }) {
  const track = el("div", { class: "track wide", "aria-hidden": "true" }, el("i", { class: left < 20 ? "low" : "" }));
  track.firstChild.style.width = `${(left / full) * 100}%`;
  return [el("p", { class: "balance" }, `${left} of ${full} credits left`), track, muted(filled_up ? `Filled up to ${full} again ${until(filled_up)}.` : "They are filled up again a day after you first use them.")];
}

const drawUse = (entry) => el("li", { class: "use" }, el("a", { href: `/?chat=${entry.chat_id}`, "data-key": `use${entry.id}` }, entry.text), el("b", {}, number(entry.used.total, "credit")),
  meta(clock(entry.time), ...entry.used.items.map((item) => `${item.words}: ${item.credits}`)));

// ---- Keeping the page up to date ----

async function refresh() {
  me = await call("/api/me");
  draw($("account"), { name: me.name, credits: me.credits }, here === "my_agents" ? networkBar : accountBar);
  if ($("chats")) draw($("chats"), [me.chats, location.search], ([chats]) => drawChats(chats));
  $("ai").hidden = !me.ai;
  const reason = me.ai ? `${me.ai}. Your chats and results are still here.` : "";
  if ($("ai").textContent !== reason) $("ai").textContent = reason;
  if (here === "chat") {
    chat = chatId() ? await call(`/api/chats/${chatId()}`) : null;
    drawChat();
  } else if (here === "my_agents") {
    $("owner").textContent = me.name;
    draw($("mine"), me.agents, (all) => all.map(drawMine));
  } else {
    const usage = await call("/api/usage");
    draw($("balance"), usage, drawBalance);
    draw($("uses"), usage.entries, (all) => (all.length ? all.map(drawUse) : el("li", { class: "muted" }, "Nothing yet. Your first task will show up here.")));
  }
  const first = document.body.classList.contains("loading");
  document.body.classList.remove("loading");
  if (first && location.hash === "#add") $("add-panel")?.scrollIntoView();  // It was hidden while the page loaded.
}

let lost = false;
async function keepFresh() {
  try {
    await refresh();
    if (lost) notify("");
    lost = false;
  } catch (error) {
    if (error.status === 401) { location.href = "/login"; return; }
    if (error.status === 404 && here === "chat") { location.href = "/"; return; }
    lost = true;
    notify(error.message);
  }
  setTimeout(keepFresh, here === "chat" && isWorking() ? 1000 : 2500);
}

if (!$("entry")) {
  if (here === "chat") {
    $("ideas").append(...IDEAS.map((idea) => {
      const button = el("button", { type: "button" }, idea);
      button.addEventListener("click", () => { $("text").value = idea; $("text").focus(); });
      return el("li", {}, button);
    }));
    $("composer").addEventListener("submit", send);
    $("text").addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); $("composer").requestSubmit(); }
    });
    $("stop").addEventListener("click", () => busy($("stop"), async () => { await call(`/api/chats/${chatId()}/stop`, {}); await refresh(); }).then(startTyping));
    startTyping();
  }
  keepFresh();
}
