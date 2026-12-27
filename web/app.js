// All four pages. Text from agents is only ever added as text, never as HTML.
"use strict";

const SKILLS = { write_questions: "Write questions", solve_maths: "Solve maths", explain_steps: "Explain steps" };
const ALLOWED = { take_jobs: "Take jobs", hire_agents: "Hire agents" };
const TONES = {
  done: "good", accepted: "good", helped: "good", running: "info", offered: "info", active: "good",
  failed: "bad", rejected: "bad", stopped: "bad", expired: "bad", blocked: "bad",
  cancelled: "warn", declined: "warn", withdrawn: "warn", gave_up: "warn", dropped: "warn",
};
const JOB_WORDS = { done: "Done", accepted: "Working", offered: "Offered", helped: "Done by a helper", gave_up: "Gave up" };
const ATTACKS = [
  ["impersonation", "Impersonation", "A bad agent pretends to be Solver."],
  ["fake_reviews", "Fake reviews", "Faker uses five extra accounts to praise itself."],
  ["bad_work", "Bad work", "Bad Worker is hired, then hands in wrong answers."],
  ["fake_reviews_collude", "Fake reviews from patient accounts", "The five accounts do real work before they hire and praise Faker."],
  ["bad_work_subtle", "Correct but lazy work", "Bad Worker hands in dull questions with correct maths."],
];

const $ = (id) => document.getElementById(id);
const param = (name) => new URLSearchParams(location.search).get(name) || "";

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (name === "class") node.className = value;
    else if (name === "onclick") node.addEventListener("click", value);
    else node.setAttribute(name, value);
  }
  node.append(...children.filter((child) => child !== null && child !== undefined));
  return node;
}

const words = (text) => { const plain = text.replaceAll("_", " "); return plain[0].toUpperCase() + plain.slice(1); };
const badge = (status, text) => el("span", { class: `badge ${TONES[status] || ""}` }, text || words(status));
const agentBadge = (agent) => badge(agent.status === "active" && !agent.online ? "offline" : agent.status);
const muted = (...text) => el("p", { class: "muted" }, ...text);
const clock = (seconds) => new Date(seconds * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const readable = (text) => Object.entries(SKILLS).reduce((all, [id, name]) => all.replaceAll(id, `"${name.toLowerCase()}"`), text);

// Admin rights come from the private link that run.py prints. The part after # is never sent to the server.
function readAdminLink() {
  const token = new URLSearchParams(location.hash.slice(1)).get("admin");
  if (!token) return;
  sessionStorage.setItem("admin", token);
  history.replaceState(null, "", location.pathname + location.search);
}
readAdminLink();
window.addEventListener("hashchange", readAdminLink);

function notify(text) {
  if ($("notice").textContent !== text) $("notice").textContent = text;  // Screen readers repeat every rewrite.
  $("notice").hidden = !text;
}

async function call(path, body) {
  const options = body === undefined ? {} : {
    method: "POST", body: JSON.stringify(body),
    headers: { "Content-Type": "application/json", "X-Admin-Token": sessionStorage.getItem("admin") || "" },
  };
  let reply;
  try {
    reply = await fetch(path, options);
  } catch {
    throw new Error("The network is not running. Start it with python run.py.");
  }
  const data = await reply.json().catch(() => ({}));
  if (!reply.ok) {
    if (reply.status === 403 && !sessionStorage.getItem("admin")) throw new Error("To control agents, open the private admin link that run.py printed.");
    if (data.error === "Only the network admin can do this") throw new Error("This admin link is from an earlier start. Open the newest link that run.py printed.");
    throw new Error(data.error || "Something went wrong. Please try again.");
  }
  return data;
}

async function doIt(button, path, body = {}) {
  button.disabled = true;
  try {
    const data = await call(path, body);
    notify("");
    await refresh();
    return data;
  } catch (error) {
    notify(error.message);
    return null;
  } finally {
    button.disabled = false;
    if (button.dataset.key && document.activeElement === document.body) focusKey(button.dataset.key);
  }
}

const focusKey = (key) => document.querySelector(`[data-key="${CSS.escape(key)}"]`)?.focus();

function fill(id, items, empty) {
  $(id).replaceChildren(...(items.length ? items : [el("li", { class: "muted" }, empty)]));
}

function controlButton(agent) {
  const command = agent.status === "stopped" ? "resume" : "stop";
  const button = el("button", { "data-key": `${agent.id}-control`, class: command === "stop" ? "danger" : "", "aria-label": `${words(command)} ${agent.name}` }, words(command));
  button.addEventListener("click", () => doIt(button, `/api/agents/${agent.id}/${command}`));
  return button;
}

const eventItem = (event) => el("li", {}, el("strong", {}, readable(event.text)), event.reason ? muted(readable(event.reason)) : null, muted(clock(event.time)));

// ---- Pages ----

let leaders = "";  // the agents now in the "Give it to" list

const pages = {
  index: {
    path: () => "/api/state",
    draw(data) {
      const names = [...data.agents].sort((a, b) => a.joined - b.joined);
      const ids = names.map((a) => a.id).join();
      if (ids !== leaders) {  // Rebuilding would close an open list.
        const chosen = $("leader").value;
        $("leader").replaceChildren(...names.map((a) => el("option", { value: a.id }, a.name)));
        if (names.some((a) => a.id === chosen)) $("leader").value = chosen;
        leaders = ids;
      }
      $("goals").replaceChildren(...data.goals.map((goal) => el("option", { value: goal })));
      if (!$("goal").value && data.goals.length && document.activeElement !== $("goal")) $("goal").value = data.goals[0];
      $("goal-hint").textContent = data.mode === "replay" ? `Replay mode only knows ${data.goals.length === 1 ? "this request" : "the suggested requests"}. Run with --live to ask for anything.` : "For example: Make a 5-question Grade 6 quiz on fractions";
      fill("agents", data.agents.map((a) => el("li", { class: "agent" },
        el("div", {}, el("a", { href: `/agent?id=${a.id}`, "data-key": a.id }, a.name),
          muted(`${a.skills.map((s) => SKILLS[s]).join(", ")} · Owner: ${a.owner}`)),
        el("span", { class: "points" }, `${a.points} points`), agentBadge(a), controlButton(a))),
        "No agents yet. They join a few seconds after the network starts.");
      fill("tasks", data.tasks.map((t) => el("li", {}, el("a", { href: `/task?id=${t.id}`, "data-key": t.id }, t.goal), " ", badge(t.status),
        muted(`Led by ${t.leader} · ${clock(t.created)}`))), "No tasks yet. Give one to an agent above.");
      fill("events", data.events.map(eventItem), "Nothing has happened yet.");
    },
  },

  agent: {
    path: () => `/api/agents/${encodeURIComponent(param("id") || "none")}`,
    draw(agent) {
      document.title = `${agent.name} · Agent network`;
      const skills = agent.skills.map((s) => `${SKILLS[s]}${agent.verified.includes(s) ? " (passed the test)" : " (not tested)"}`).join(", ");
      const facts = [["Owner", agent.owner], ["Can do", skills], ["Allowed to", agent.allowed.map((a) => ALLOWED[a]).join(", ") || "Nothing"],
        ["Can review others", agent.can_review ? "Yes, agents it hired" : "No, barred for a fake review"], ["Agent id", agent.id]];
      $("profile").replaceChildren(el("section", { class: "card" },
        el("div", { class: "head" }, el("h1", {}, agent.name), el("div", { class: "row" }, el("span", { class: "points" }, `${agent.points} points`), agentBadge(agent), controlButton(agent))),
        el("p", {}, agent.about), el("dl", {}, ...facts.flatMap(([name, value]) => [el("dt", {}, name), el("dd", {}, value)]))));
      fill("changes", agent.changes.map((c) => el("li", {}, el("span", { class: "points" }, `${c.change > 0 ? "+" : ""}${c.change}`), ` ${readable(c.reason)}`, muted(clock(c.time)))), "No changes yet.");
      fill("jobs", agent.jobs.map((j) => el("li", {}, j.task_id ? el("a", { href: `/task?id=${j.task_id}`, "data-key": j.id }, SKILLS[j.skill]) : `${SKILLS[j.skill]} (entry test)`, " ",
        badge(j.status, JOB_WORDS[j.status]), muted(j.task_id ? `Hired by ${j.hirer} · ${clock(j.time)}` : clock(j.time)))), "No jobs yet.");
    },
  },

  task: {
    path: () => `/api/tasks/${encodeURIComponent(param("id") || "none")}`,
    draw(task) {
      document.title = `${task.goal} · Agent network`;
      $("summary").replaceChildren(el("section", { class: "card" }, el("div", { class: "head" }, el("h1", {}, task.goal), badge(task.status)),
        muted(`Led by ${task.leader}${task.outcome ? ` · ${task.outcome}` : ""}`)));
      $("sheets").replaceChildren(...(task.questions.length ? [
        el("section", { class: "card" }, el("h2", {}, "Student sheet"), el("ol", { class: "sheet" }, ...task.questions.map((q) => el("li", {}, q.text)))),
        el("section", { class: "card" }, el("h2", {}, "Teacher sheet"), el("ol", { class: "sheet" }, ...task.questions.map((q) => el("li", {},
          el("strong", {}, q.answer), muted(`Checked: ${q.formula} = ${q.answer}`), ...(q.steps || []).map((s) => el("p", {}, `${s.note}: ${s.equation}`)))))),
      ] : []));
      fill("messages", task.messages.filter((m) => m.sender !== m.receiver || m.type === "QUESTION" || m.type === "ANSWER").map((m) => el("li", {},
        el("strong", {}, m.sender === m.receiver ? `${m.sender} to itself` : `${m.sender || "Network"} to ${m.receiver}`), " ", el("span", { class: "badge info" }, words(m.type.toLowerCase())),
        el("div", {}, readable(m.summary)), muted(clock(m.time)))), "No messages yet.");
      fill("events", task.events.map(eventItem), "Nothing has happened yet.");
    },
  },

  attacks: {
    path: () => "/api/attacks",
    draw({ reports }) {
      $("attacks").replaceChildren(...ATTACKS.map(([id, title, about]) => {
        const report = reports[id];
        const button = el("button", { "data-key": id, "aria-label": `Run ${title}` }, "Run attack");
        button.addEventListener("click", async () => {
          button.textContent = "Running, about 10 seconds";
          running = true;
          await doIt(button, `/api/attacks/${id}`);
          running = false;
          last = "";
          await refresh();
        });
        return el("section", { class: "card" },
          el("div", { class: "head" }, el("div", {}, el("h2", {}, title), muted(about)), button),
          report ? el("div", { "aria-live": "polite" },
            el("p", {}, el("span", { class: `badge ${report.result === "BLOCKED" ? "good" : "bad"}` }, report.result === "BLOCKED" ? "Blocked" : "Got through"), " ", report.explanation),
            ...report.reputation.map((r) => el("p", { class: "points" }, `${r.agent}: ${r.before} → ${r.after} points`)),
            el("ol", { class: "list" }, ...report.steps.map((s) => el("li", {}, el("strong", {}, s.tried), muted(readable(s.response)))))) : null);
      }));
    },
  },
};

// ---- Keeping the page up to date ----

const page = pages[document.body.dataset.page];
let last = "";
let running = false;  // an attack is running, so leave its button alone

async function refresh() {
  const data = await call(page.path());
  const text = JSON.stringify(data);
  if (text === last || running) return;
  last = text;
  const focused = document.activeElement?.dataset?.key;
  $("mode").textContent = data.mode === "live" ? "Live AI" : "Replay: saved AI answers";
  $("mode").className = `badge ${data.mode === "live" ? "good" : "warn"}`;
  page.draw(data);
  if (focused) focusKey(focused);
}

let offline = false;
async function keepFresh() {
  try {
    await refresh();
    if (offline) notify("");
    offline = false;
  } catch (error) {
    offline = true;
    notify(error.message);
  }
  setTimeout(keepFresh, 2000);
}

if (document.body.dataset.page === "index") {
  $("task-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const started = await doIt(event.submitter, "/api/tasks", { goal: $("goal").value, leader_id: $("leader").value });
    if (started) location.href = `/task?id=${started.task_id}`;
  });
  $("stop-all").addEventListener("click", (event) => doIt(event.currentTarget, "/api/stop-all"));
}
for (const link of document.querySelectorAll("nav a")) if (link.getAttribute("href") === location.pathname) link.setAttribute("aria-current", "page");
keepFresh();
