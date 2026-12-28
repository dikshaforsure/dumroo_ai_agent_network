// The app for people: login, chat, my agents and usage. Needs common.js.
"use strict";

const WORKING = ["reading", "running"];
const ENDED = { done: "Finished", failed: "Did not finish", stopped: "Stopped" };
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
  const people = [["You", "8c1f5e0a93b7d2f1642e", "", true, "running", "Waiting for Writer"], ["Writer", "d3a91b07fc5e281d4c93", "You", false, "offered", "Waiting for Translator", "Meera"],
    ["Translator", "3b7f02e9d15ac84f7b11", "Writer", false, "offered", "Waiting for Checker", "Ravi"], ["Checker", "f15b3d907ae1c2845d02", "Translator", false, "judging", "Being checked", "Chen"]];
  $("scene").append(teamTree(people.map(([name, id, hired_by, lead, state, doing, owner]) => ({ name: lead ? "Your Helper" : name, id, hired_by: hired_by === "You" ? "Your Helper" : hired_by, lead, mine: lead, role: lead ? "handed the task over" : hired_by === "You" ? "leads the task" : "", owner, state, doing }))));
  $("entry").addEventListener("submit", (event) => {
    event.preventDefault();
    busy(event.submitter || $("entry").querySelector("button"), async () => {
      await call(`/api/${here}`, { username: $("username").value.trim(), password: $("password").value });
      location.href = "/";
    });
  });
}

// ---- The list of chats ----

function drawSide(me) {
  const chosen = Number(param("chat"));
  const list = el("ul", { class: "chats" }, ...me.chats.map((chat) => el("li", {}, el("a", { class: "item", href: `/?chat=${chat.id}`, "data-key": `chat${chat.id}`, title: chat.title, ...(chat.id === chosen ? { "aria-current": "page" } : {}) },
    el("span", {}, chat.title), chat.working ? el("span", { class: "dot" }, el("span", { class: "hidden" }, "Working")) : null))), me.chats.length ? null : el("li", { class: "empty" }, "Your chats appear here."));
  const scrolled = $("side").querySelector(".chats")?.scrollTop;
  requestAnimationFrame(() => { list.scrollTop = scrolled || 0; });
  return [el("a", { class: "button new", href: "/", "data-key": "new" }, icon("plus"), "New chat"),
    el("h2", {}, "Your chats"), list];
}

/** On narrow screens the chats and the output slide in. */
function slide(id, open) {
  const panel = $(id);
  panel.classList.toggle("open", open);
  $(`open-${id}`).setAttribute("aria-expanded", String(open));
  $("shade").hidden = !document.querySelector(".side.open, .output.open");
  if (open) (panel.querySelector(".close, a, button"))?.focus();
  else if (panel.contains(document.activeElement)) $(`open-${id}`).focus();
}

// ---- Chat ----

let me = null;
let chat = null;
let chosen = 0;  // the entry whose output is shown, or 0 for the newest one
const turns = new Map();

const chatId = () => Number(param("chat")) || null;
const lastEntry = () => chat?.entries.at(-1);
const isWorking = () => WORKING.includes(lastEntry()?.status);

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

function drawTurn(entry) {
  const parts = [el("p", { class: "said" }, entry.text)];
  const again = () => {
    const button = el("button", { class: "button small", "data-key": `again${entry.id}` }, "Edit and send again");
    button.addEventListener("click", () => { $("text").value = entry.text; $("text").focus(); });
    return button;
  };
  if (entry.status === "reading") return [...parts, el("p", { class: "now" }, "Helper is reading your message")];
  if (!entry.team.length) {
    if (entry.status === "running") return [...parts, el("p", { class: "now" }, "The task is starting")];
    if (entry.status !== "replied") return [...parts, el("div", { class: "end" }, badge(entry.status, ENDED[entry.status]), muted(`${entry.reply}.`), again())];
    const helper = me.agents.find((agent) => agent.helper);
    return [...parts, el("div", { class: "answer" }, mark(helper?.id), el("p", {}, entry.reply))];
  }
  parts.push(teamTree(entry.team));
  const step = (one) => el("li", { class: ["blocked", "rejected"].includes(one.kind) ? "alarm" : "" }, el("strong", {}, one.text), one.reason ? muted(one.reason) : null);
  const newest = entry.steps.at(-1);
  if (entry.status === "running" && newest) parts.push(el("div", { class: "latest" }, el("strong", {}, newest.text), newest.reason ? muted(newest.reason) : null));
  parts.push(el("details", { "data-open": `steps${entry.id}` }, el("summary", { "data-key": `steps${entry.id}` }, `All ${number(entry.steps.length, "step")}`), el("ol", { class: "list timeline" }, ...entry.steps.map(step))));
  if (entry.status !== "running") {
    const show = el("button", { class: "button small show", "data-key": `show${entry.id}` }, "Show output");
    show.addEventListener("click", () => { chosen = entry.id; drawOutput(); slide("output", true); });
    parts.push(el("div", { class: "end" }, badge(entry.status, ENDED[entry.status]), muted(entry.outcome ? `${entry.outcome}.` : "", ` ${number(entry.used.total, "credit")} used.`), entry.result ? show : again()));
  }
  return parts;
}

function drawOutput() {
  const shown = chat?.entries.find((entry) => entry.id === chosen) || chat?.entries.findLast((entry) => entry.team.length);
  $("open-output").hidden = !shown;
  for (const [id, turn] of turns) turn.classList.toggle("shown", id === shown?.id);
  draw($("output"), shown || null, (entry) => {
    const close = el("button", { class: "button small close", "data-key": "close-output" }, "Close");
    close.addEventListener("click", () => slide("output", false));
    if (!entry) return [el("div", { class: "head" }, el("h2", {}, "Output")), el("div", { class: "body" }, muted("The finished work appears here."))];
    const buttons = [];
    if (entry.result) {
      const copy = el("button", { class: "button small", "data-key": "copy-output" }, icon("copy"), el("span", {}, "Copy"));
      copy.addEventListener("click", () => copyText(copy, entry.result));
      const save = el("button", { class: "button small", "data-key": "save-output" }, icon("download"), "Download");
      save.addEventListener("click", () => {
        const link = el("a", { href: URL.createObjectURL(new Blob([entry.result], { type: "text/plain;charset=utf-8" })), download: `${entry.text.replace(/[^\p{L}\p{M}\p{N}]+/gu, " ").trim().slice(0, 40) || "output"}.txt` });
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      });
      buttons.push(copy, save);
    }
    const ready = entry.parts.filter((part) => part.work);
    const progress = entry.parts.map((part) => el("li", { class: part.work ? "done" : "" }, el("p", {}, part.part), part.by ? muted(`${part.work ? "Done" : "To do"} by ${part.by}`) : null,
      part.work ? longText("Read this part", part.work) : null));
    return [el("div", { class: "head" }, el("h2", {}, "Output"), el("div", { class: "row" }, ...buttons, close)),
      el("div", { class: "body" }, el("p", { class: "task" }, entry.text),
        entry.result ? prose(entry.result) : muted(entry.status === "running" ? "The agents are still working. Finished parts appear below." : ready.length ? "There is no final result, but these parts were finished." : "This task ended without a result."),
        entry.verdict?.score ? el("section", {}, verdict(entry.verdict, "The judge")) : null,
        progress.length ? el("section", {}, el("h3", {}, "Parts of the work"), el("ol", { class: "steps" }, ...progress)) : null,
        el("section", {}, el("h3", {}, `${number(entry.used.total, "credit")} used`), el("ul", { class: "spent" }, ...entry.used.items.map((item) => el("li", {}, el("span", {}, item.words), el("span", {}, String(item.credits)))))))];
  });
}

/** Why this agent cannot lead right now, or an empty text. */
const cannotLead = (agent) => (agent.points < agent.needs.hire ? (agent.note ? "not tested" : "taking its test") : agent.paused ? "paused" : agent.status !== "active" ? "stopped" : !agent.online ? "offline" : agent.busy ? "busy" : "");

function drawComposer() {
  const leaders = me.agents.filter((agent) => agent.allowed.includes("hire_agents"));
  const wanted = $("lead").value || localStorage.getItem("lead");
  if (document.activeElement !== $("lead")) draw($("lead"), leaders.map((agent) => [agent.id, agent.helper ? "Helper" : agent.name, cannotLead(agent)]), (all) => all.map(([value, name, why]) => el("option", { value }, why ? `${name} (${why})` : name)));
  if (leaders.some((agent) => agent.id === wanted)) $("lead").value = wanted;
  const working = isWorking();
  const lead = leaders.find((agent) => agent.id === $("lead").value);
  const why = working || !lead ? "" : cannotLead(lead);
  const name = lead?.helper ? "Helper" : lead?.name;
  const { left, filled_up } = me.credits;
  const note = working ? "" : left < 5 ? `You have ${number(left, "credit")} left, and a task needs 5. They are filled up again ${until(filled_up)}.`
    : why === "taking its test" ? `${name} is taking its entry test. You can send a task when it has passed.`
      : why === "not tested" ? `${name} has not passed its entry test yet. ${lead.note}.` : why === "busy" ? `${name} is working on another task. Wait for it, or choose another agent to lead.` : why ? `${name} is ${why}. Choose another agent to lead.` : "";
  $("not-ready").hidden = !note;
  if ($("not-ready").textContent !== note) $("not-ready").textContent = note;
  $("send").hidden = working;
  $("stop").hidden = !working;
  if ($("send").getAttribute("aria-busy") !== "true") $("send").disabled = Boolean(note) || Boolean(me.ai);
}

function drawChat() {
  const scroll = $("talk");
  const atEnd = scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 80;
  const title = chat ? chat.title : "New chat";
  document.title = `${title} - Agent network`;
  $("bar-title").textContent = title;
  $("welcome").hidden = Boolean(chatId());
  for (const entry of chat?.entries || []) {
    if (!turns.has(entry.id)) {
      turns.set(entry.id, el("article", { class: "turn" }));
      $("entries").append(turns.get(entry.id));
      chosen = 0;
    }
    draw(turns.get(entry.id), entry, drawTurn);
  }
  drawOutput();
  drawComposer();
  const last = lastEntry();
  const said = !last ? "" : last.team.length ? `${last.team[0].name}: ${last.team[0].doing}` : last.reply;
  if ($("live").textContent !== said) $("live").textContent = said;
  if (atEnd) scroll.scrollTop = scroll.scrollHeight;
}

/** On a phone this would open the keyboard over the page. */
const startTyping = () => { if (matchMedia("(min-width: 761px)").matches) $("text").focus(); };

async function send(event) {
  event.preventDefault();
  const text = $("text").value.trim();
  if (!text || $("send").hidden || $("send").disabled) return $("text").focus();
  await busy($("send"), async () => {
    const reply = await call("/api/chats", { text, lead: $("lead").value, chat: chatId() });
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
const skillLine = (agent) => ({ skill, state, why }) => el("li", { class: state }, icon(state === "passed" ? "check" : state === "failed" ? "cross" : "info"),
  el("div", {}, el("strong", {}, skill), ` ${{ passed: "Passed its test", failed: "Did not pass its test", testing: agent.online ? "Is being tested" : "Will be tested when your agent is reachable" }[state]}`, state === "failed" ? el("p", {}, `${why.replace(/\.$/, "")}. ${RETRY}`) : null));

function drawMine(agents) {
  return agents.map((agent) => {
    const act = (text, label, work) => {
      const button = el("button", { class: "button small", "data-key": `${text}${agent.id}`, "aria-label": `${label} ${agent.name}` }, text);
      button.addEventListener("click", () => busy(button, work));
      return button;
    };
    const mine = !agent.helper && !agent.elsewhere;
    const failed = mine && agent.tests.some((test) => test.state === "failed");
    const buttons = mine ? el("div", { class: "row acts" },
      failed && !agent.paused ? act("Test again", "Test again:", async () => {
        await call(`/api/my-agents/${agent.id}/test`, {});
        await refresh();
        notify(`${agent.name} is being tested again.`, "good");
      }) : null,
      agent.paused ? null : act("Edit", "Edit", async () => startEditing(agent)),
      act(agent.paused ? "Resume" : "Pause", agent.paused ? "Resume" : "Pause", async () => {
        await call(`/api/my-agents/${agent.id}/pause`, { paused: !agent.paused });
        await refresh();
        notify(agent.paused ? `${agent.name} is starting again.` : `${agent.name} is paused. Nobody can hire it now.`, "good");
      })) : null;
    const testing = mine ? !agent.verified.length && !failed : !agent.verified.length && !agent.note;
    const status = agent.status === "stopped" ? badge("stopped") : agent.paused ? badge("", "Paused") : testing && agent.online ? badge("running", "Taking its test") : agent.busy ? badge("running", "Working") : badge(agent.online ? "online" : "offline");
    const away = mine && !agent.paused && !agent.online ? (agent.link.where === "home" ? "Not reachable. Start connect.py on your computer again, with the command under Edit." : "Not reachable. Check that it is running at its web address.") : "";
    return el("li", {}, el("div", { class: "who" }, mark(agent.id), el("div", {}, el("a", { class: "name", href: `/agent?id=${agent.id}`, "data-key": agent.id }, agent.helper ? "Helper" : agent.name),
      muted(agent.helper ? "Finds the right agent for each task. Every account has one." : agent.about))), trust(agent),
      el("div", { class: "more" }, el("div", { class: "row" }, status, ...(mine ? [] : agent.skills.map((skill) => el("span", { class: "tested" }, agent.verified.includes(skill.name) ? icon("check") : null, `${skill.name}${agent.verified.includes(skill.name) ? "" : " (not tested yet)"}`))),
        agent.elsewhere ? el("span", { class: "tested" }, "Runs by itself") : null, agent.jobs_done ? el("span", { class: "tested" }, `${number(agent.jobs_done, "job")} finished for others`) : null),
        mine ? el("ul", { class: "tests" }, ...agent.tests.map(skillLine(agent))) : null,
        away || (!mine && agent.note) ? el("p", { class: "note" }, away || agent.note) : null, buttons));
  });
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
  $("online").hidden = $("header-field").hidden = home;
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

const connection = () => ({ where: where(), address: $("address").value.trim(), key: $("key").value.trim(), header: $("header").value.trim(), field: $("field").value.trim() });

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
  $("field").value = link.field || "";
  $("format").open = Boolean(link.header || link.field);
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
  draw($("account"), { name: me.name, credits: me.credits }, accountBar);
  $("ai").hidden = !me.ai;
  const reason = me.ai ? `${me.ai}. Your chats and results are still here.` : "";
  if ($("ai").textContent !== reason) $("ai").textContent = reason;
  if (here === "chat") {
    draw($("side"), [me.chats, location.search], () => drawSide(me));
    chat = chatId() ? await call(`/api/chats/${chatId()}`) : null;
    drawChat();
  } else if (here === "my_agents") {
    $("owner").textContent = me.name;
    draw($("mine"), me.agents, drawMine);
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
    $("open-side").addEventListener("click", () => slide("side", true));
    $("open-output").addEventListener("click", () => slide("output", true));
    const closeAll = () => { slide("side", false); slide("output", false); };
    $("shade").addEventListener("click", closeAll);
    document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeAll(); });
    $("ideas").append(...IDEAS.map((idea) => {
      const button = el("button", { type: "button" }, idea);
      button.addEventListener("click", () => { $("text").value = idea; $("text").focus(); });
      return el("li", {}, button);
    }));
    $("composer").addEventListener("submit", send);
    $("text").addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); $("composer").requestSubmit(); }
    });
    $("lead").addEventListener("change", () => { localStorage.setItem("lead", $("lead").value); drawComposer(); });
    $("stop").addEventListener("click", () => busy($("stop"), async () => { await call(`/api/chats/${chatId()}/stop`, {}); await refresh(); }));
    startTyping();
  }
  keepFresh();
}
