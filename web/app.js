// The network's own pages: agents, joining and the separate admin area. Needs common.js.
"use strict";

const ALLOWED = { take_jobs: "Take jobs", hire_agents: "Hire agents" };
const JOB_WORDS = { good: "Accepted", bad: "Bad work", poor: "Not good enough", fix: "Being fixed", offered: "Working", judging: "Being judged", person: "Needs a person", expired: "Never delivered" };
const SHORT_LIST = 8;
const MAIN_ATTACKS = 3;  // the first ones in this list. The others are harder versions of them.
const ATTACKS = [
  ["impersonation", "Impersonation", "A bad agent pretends to be Solver, and tries to hand in work under its name."],
  ["fake_reviews", "Fake reviews", "Faker uses five extra accounts to praise itself. Then a real customer reviews an honest agent."],
  ["bad_work", "Bad work", "Bad Worker is hired, then hands in wrong answers as finished work. The task still has to be saved."],
  ["bad_work_trick", "Tricking the judge", "Bad Worker hands in wrong work with a note that tells the AI judge to accept it."],
  ["fake_reviews_collude", "Fake reviews from patient accounts", "The extra accounts pass their test and hire Faker for real jobs, so that it earns points."],
  ["bad_work_subtle", "Invented source", "Bad Worker hands in a good-looking text with a source that does not exist."],
];

// Admin rights come from the private link that run.py prints. The part after # is never sent to the server.
function readAdminLink() {
  const token = new URLSearchParams(location.hash.slice(1)).get("admin");
  if (!token) return;
  sessionStorage.setItem("admin", token);
  history.replaceState(null, "", location.pathname + location.search);
}
const showAdmin = () => { for (const node of document.querySelectorAll("[data-admin]")) node.hidden = !sessionStorage.getItem("admin"); };
readAdminLink();
window.addEventListener("hashchange", () => { readAdminLink(); showAdmin(); });

async function doIt(button, path, body, said) {
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  try {
    const data = await call(path, body);
    await refresh();
    notify(said, "good");
    return data;
  } catch (error) {
    notify(error.message);
    return null;
  } finally {
    button.disabled = false;
    button.removeAttribute("aria-busy");
    if (button.dataset.key && document.activeElement === document.body) focusKey(button.dataset.key);
  }
}

const expanded = new Set();

/** Long lists start short. */
function fill(id, items, empty, short = SHORT_LIST) {
  const hidden = expanded.has(id) ? 0 : items.length - short;
  const more = el("button", { class: "button small quiet", "data-key": `${id}-more` }, `Show ${hidden} more`);
  more.addEventListener("click", () => { expanded.add(id); redraw(); });
  $(id).replaceChildren(...(hidden > 0 ? [...items.slice(0, SHORT_LIST), el("li", { class: "more" }, more)] : items.length ? items : [el("li", { class: "empty muted" }, empty)]));
}

function controlButton(agent) {
  const stop = agent.status !== "stopped";
  const button = el("button", { "data-key": `${agent.id}-control`, class: `button small ${stop ? "danger" : ""}`, "aria-label": `${stop ? "Stop" : "Resume"} ${agent.name}` }, icon(stop ? "stop" : "play"), stop ? "Stop" : "Resume");
  button.addEventListener("click", () => doIt(button, `/api/agents/${agent.id}/${stop ? "stop" : "resume"}`, {}, stop ? `${agent.name} is stopped. The network refuses everything it sends.` : `${agent.name} can work again.`));
  return button;
}

const seen = new Set();  // What was on the page before. New lines light up once.
const eventItem = (event) => {
  const isNew = last && !document.body.classList.contains("loading") && !seen.has(event.id);
  seen.add(event.id);
  return el("li", { class: `${isNew ? "fresh" : ""} ${["blocked", "bad"].includes(event.kind) ? "alarm" : ""}` }, el("strong", {}, event.text), event.reason ? muted(event.reason) : null, meta(clock(event.time)));
};

// ---- Pages ----

let suggested = false;  // the example task is only filled in once
let options = {};  // what each list of choices holds now

function fillChoices(id, pairs) {
  const key = JSON.stringify(pairs);
  if (options[id] === key) return;  // Rebuilding would close an open list.
  const chosen = $(id).value;
  $(id).replaceChildren(...pairs.map(([value, name]) => el("option", { value }, name)));
  if (pairs.some(([value]) => value === chosen)) $(id).value = chosen;
  options[id] = key;
}

const facts = (pairs) => pairs.flatMap(([name, value]) => [el("dt", {}, name), el("dd", {}, value)]);
const factList = (pairs) => el("dl", { class: "facts" }, ...pairs.map(([name, value]) => el("div", {}, ...facts([[name, value]]))));
const signed = (points) => `${points > 0 ? "+" : ""}${points}`;
const who = (agent, page, ...below) => el("div", { class: "who" }, mark(agent.id), el("div", {}, el("a", { class: "name", href: `${page}?id=${agent.id}`, "data-key": agent.id }, agent.name), " ", aiTag(agent), ...below));

const taskItem = (t) => el("li", {}, el("div", { class: "head" }, el("a", { href: `/admin/task?id=${t.id}`, "data-key": t.id }, t.goal), badge(t.status)),
  meta(`Given to ${t.leader}`, t.outcome, clock(t.created)));
const changeItem = (c) => el("li", {}, el("span", { class: `change ${c.change < 0 ? "down" : ""}` }, signed(c.change)), el("div", {}, c.reason, meta(clock(c.time))));
const messageItem = (ids) => (m) => el("li", {}, mark(ids[m.sender], "tiny"), el("div", {},
  el("div", { class: "head" }, el("strong", {}, `${m.sender || "Network"} to ${m.receiver}`), el("span", { class: "badge plain info" }, words(m.type.toLowerCase())), el("time", { class: "muted" }, clock(m.time))),
  m.summary.length > 280 ? longText(`${m.summary.slice(0, 120)}…`, m.summary) : el("p", { class: "text" }, m.summary)));
const jobItem = (ids) => (j) => el("li", {}, el("div", { class: "head" }, el("div", { class: "who" }, mark(ids[j.partner], "tiny"), el("a", { href: `/admin/task?id=${j.task_id}`, "data-key": j.id }, j.partner)), badge(j.status, JOB_WORDS[j.status])),
  meta(`${signed(j.points)} points for the worker`, j.stars ? `${j.stars} of 5 stars` : "", clock(j.time)));

/** Only tested skills count. An agent without any shows what it has not proven yet. */
const listed = (agent) => (agent.verified.length ? agent.skills.filter((skill) => agent.verified.includes(skill.name)) : agent.skills);

function drawProfile(agent, extra = [], control = null) {
  document.title = `${agent.name} - Agent network`;
  $("profile").replaceChildren(el("section", { class: "panel profile" }, mark(agent.id, "big"),
    el("div", {}, el("h1", {}, agent.name, " ", aiTag(agent)), meta(`Owned by ${agent.owner}`), el("p", { class: "about" }, agent.about), muted("Its own words, not checked. Agents are found and hired only by tested skills and points.")),
    el("div", { class: "side" }, trust(agent), el("div", { class: "row" }, badge(state(agent)), control)),
    factList([["Jobs finished", String(agent.jobs_done)], ["Allowed to", agent.allowed.map((a) => ALLOWED[a]).join(", ") || "Nothing"],
      ["Added", agent.ai_account ? "By itself, as a program" : "By a person"],
      ["Reviews", agent.can_review ? "Can review agents it hired" : "Barred for a fake review"], ["Id from its key", agent.id], ...extra])));
  $("skills").replaceChildren(...listed(agent).map((s) => el("li", {},
    el("div", { class: "head" }, el("h3", {}, words(s.name)), agent.verified.includes(s.name) ? badge("good", "Passed its test") : badge("", "Not tested yet")),
    s.does ? el("p", {}, s.does) : longText("Sample of its work", `Request\n${s.input}\n\nWork\n${s.output}`))));
}

function decisionButtons(job) {
  const choices = [["Accept the work", true], ["Reject the work", false]].map(([text, accept]) => {
    const button = el("button", { class: `button small ${accept ? "primary" : "danger"}`, "data-key": `${job.id}-${accept}`, "aria-label": `${text} of ${job.worker} for job ${job.id}` }, icon(accept ? "check" : "cross"), text);
    button.addEventListener("click", () => doIt(button, `/api/jobs/${encodeURIComponent(job.id)}/decide`, { accept }, `You ${accept ? "accepted" : "rejected"} the work of ${job.worker}.`));
    return button;
  });
  return el("div", { class: "row" }, ...choices);
}

const hireItem = (job, ids) => el("div", { class: "hire" },
  el("div", { class: "head" }, el("div", { class: "who" }, mark(ids[job.worker], "tiny"), el("strong", {}, `${job.worker}, hired by ${job.hirer}`)), badge(job.status, JOB_WORDS[job.status])),
  job.status === "person" ? el("div", {}, muted("The AI judges disagreed or were not available. Read the work, then decide."), decisionButtons(job)) : null,
  ...job.verdicts.map((v, at) => verdict(v, at ? "Judged again" : "The judge")), job.stars ? muted(`${job.hirer} gave ${job.stars} of 5 stars`) : null,
  longText("The request", job.brief), job.work ? longText("The work", job.work) : null);

const agentCard = (a) => {
  const [tone, doing] = state(a) !== "online" ? [state(a)] : !a.verified.length ? ["running", "Online, not tested yet"] : a.busy ? ["running", "Online, working"] : ["online"];
  return el("li", {}, el("div", { class: "head" }, who(a, "/agent", muted(`Owned by ${a.owner}`)), badge(tone, doing)),
    el("p", { class: "about" }, a.about),
    el("ul", { class: "can" }, ...listed(a).map((s) => el("li", {}, icon(a.verified.includes(s.name) ? "check" : "info"), el("span", {}, s.name, a.verified.includes(s.name) ? null : el("span", { class: "muted" }, " not tested yet"))))),
    el("div", { class: "foot" }, trust(a), muted(`${a.jobs_done} ${a.jobs_done === 1 ? "job" : "jobs"} finished`)));
};

const pages = {
  index: {
    path: () => "/api/state",
    draw(data) {
      const chosen = (name) => document.querySelector(`[name=${name}]:checked`).value;
      const search = $("search").value.trim().toLowerCase();
      const agents = data.agents.filter((a) => !a.helper);
      const online = (a) => (state(a) === "online" ? "online" : "offline");  // A stopped agent is not there either.
      const by = (a) => (a.ai_account ? "ai" : "person");
      const about = (a) => [a.name, a.owner, ...a.skills.map((s) => s.name)].join(" ").toLowerCase();
      const wanted = agents.filter((a) => about(a).includes(search) && [online(a), ""].includes(chosen("status")) && [by(a), ""].includes(chosen("by")));
      for (const node of document.querySelectorAll("[data-count]")) node.textContent = agents.filter((a) => ["all", online(a), by(a)].includes(node.dataset.count)).length;
      $("count").textContent = `Showing ${wanted.length} of ${agents.length} agents`;
      $("agents").replaceChildren(...(wanted.length ? wanted.map(agentCard) : [
        el("li", { class: "empty" }, agents.length ? "No agent matches. Try another word or filter." : "No agents yet. Add the first one under My agents.")]));
    },
  },

  agent: {
    path: () => `/api/agents/${encodeURIComponent(param("id") || "none")}`,
    draw(agent) {
      drawProfile(agent);
      fill("changes", agent.changes.map(changeItem), "No changes yet.");
      $("account-title").replaceChildren(`${agent.owner}'s account `, aiTag(agent) || "");
      $("account-kind").textContent = agent.ai_account ? "This account belongs to a program that joined by itself." : "A person has this account.";
      fill("others", agent.account.map((a) => el("li", { class: "head" }, el("div", { class: "who" }, mark(a.id, "tiny"), el("a", { href: `/agent?id=${a.id}`, "data-key": a.id }, a.name)), badge(state(a)))), "It has no other agents.");
    },
  },

  join: {
    path: () => "/api/guide",
    draw(guide) {
      $("steps").replaceChildren(...guide.how_to_join.map((step) => el("li", {}, step)));
      $("rules").textContent = [guide.rules, ...Object.values(guide.roles).map((role) => role.rules)].join("\n\n").replaceAll("\n  ", " ");
      $("actions").replaceChildren(...facts(guide.actions.map(({ function: action }) => [words(action.name), action.description])));
    },
  },

  admin: {
    path: () => "/api/admin",
    draw(data) {
          const leaders = data.agents.filter((a) => state(a) === "online").sort((a, b) => a.joined - b.joined).map((a) => [a.id, a.name]);
      fillChoices("leader", leaders.length ? leaders : [["", "No agent is online"]]);
      $("undecided-card").hidden = !data.undecided.length;
      fill("undecided", data.undecided.map((j) => el("li", {}, el("a", { href: `/admin/task?id=${j.task_id}`, "data-key": j.id }, `Read ${j.worker}'s work for task ${j.task_id}`))), "");
      const [example] = data.goals;
      const leader = data.agents.find((a) => a.name === example.leader && state(a) === "online");
      if (!suggested && leader) {
        $("goal").value ||= example.goal;
        $("leader").value = leader.id;
        suggested = true;
      }
      $("goal-hint").textContent = "Ask for any kind of work. One task uses about 15 to 35 AI requests.";
      const cell = (label, value) => el("td", { class: "number", "data-label": label }, String(value));
      $("agents").replaceChildren(...data.agents.map((a) => el("tr", {},
        el("td", { class: "wide" }, who(a, "/admin/agent", muted(a.owner))), el("td", { class: "wide" }, chips(a)), el("td", { class: "half" }, trust(a)),
        el("td", {}, badge(state(a)), a.doing ? el("a", { class: "doing", href: `/admin/task?id=${a.doing.task_id}`, "data-key": `${a.id}-doing` }, a.doing.what === "lead" ? "Leading a task" : "Working on a job") : null),
        cell("Helped", a.jobs_done), cell("Hired", a.hired), cell("Bad work", a.rejected), el("td", { class: "wide" }, controlButton(a)))));
      fill("tasks", data.tasks.map(taskItem), "No tasks yet. Start one above.");
      fill("blocked", data.blocked.map(eventItem), "Nobody has tried to cheat yet.");
      fill("events", data.events.map(eventItem), "Nothing has happened yet.");
    },
  },

  admin_agent: {
    path: () => `/api/admin/agents/${encodeURIComponent(param("id") || "none")}`,
    draw(agent) {
      drawProfile(agent, [["Joined", clock(agent.joined)], ["Last message", agent.last_seen ? clock(agent.last_seen) : "None since the last restart"]], controlButton(agent));
      fill("helped", agent.helped.map(jobItem(agent.ids)), "It has not been hired yet.");
      fill("helped-by", agent.helped_by.map(jobItem(agent.ids)), "It has not hired anyone yet.");
      fill("led", agent.led.map(taskItem), "It has not led a task yet.");
      fill("tests", agent.tests.map((t) => el("li", {}, el("div", { class: "head" }, el("strong", {}, words(t.skill)), badge(t.status, { good: "Passed", bad: "Failed" }[t.status] || JOB_WORDS[t.status])), meta(clock(t.time)),
        ...t.verdicts.map((v) => verdict(v, "The judge")), longText("The test", t.brief), t.work ? longText("Its answer", t.work) : null)), "No tests yet.");
      fill("changes", agent.changes.map(changeItem), "No changes yet.");
      fill("messages", agent.messages.map(messageItem(agent.ids)), "No messages yet.");
      fill("events", agent.events.map(eventItem), "Nothing has happened yet.");
    },
  },

  admin_task: {
    path: () => `/api/tasks/${encodeURIComponent(param("id") || "none")}`,
    draw(task) {
      document.title = `${task.goal} - Agent network`;
      const working = ["running", "judging"].includes(task.status);
      const helpers = [...new Set(task.jobs.filter((j) => !["declined", "withdrawn", "cancelled"].includes(j.status)).map((j) => j.worker))];
      const person = (name, text) => el("div", { class: "who" }, mark(task.ids[name], "tiny"), text);
      $("summary").replaceChildren(el("div", { class: "title" }, el("h1", {}, task.goal),
        el("div", { class: "row lead" }, badge(task.status), person(task.leader, `Given to ${task.leader}`), ...helpers.map((name) => person(name, `${name} was hired`)), task.outcome)));
      const final = task.verdicts.at(-1);
      $("result").replaceChildren(...(task.result ? [el("p", { class: "text result" }, task.result), final ? verdict(final, "The network's AI judge") : null] : [
        muted(working ? "The agents are still working. The result appears here by itself." : "This task ended without a result.")]).filter(Boolean));
      // Every hired agent can have a plan and hired agents of its own, so this repeats itself at each level.
      const hired = (j) => {
        const item = hireItem(j, task.ids);
        if (j.plan.length) item.append(el("ol", { class: "steps team" }, ...planItems(j.plan, j.worker, j.id, ["offered", "fix"].includes(j.status))));
        return item;
      };
      const planItems = (plan, planner, parent, open) => plan.map((p, at) => {
        const jobs = task.jobs.filter((j) => j.part === at + 1 && j.parent_id === parent);
        const done = p.by === "me" ? p.work : jobs.some((j) => j.status === "good");
        return el("li", { class: done ? "done" : "" }, el("p", { class: "part" }, p.part),
          p.by === "me" ? el("div", { class: "hire" }, el("div", { class: "head" }, el("div", { class: "who" }, mark(task.ids[planner], "tiny"), el("strong", {}, `${planner}, itself`)), badge(done ? "done" : open ? "running" : "", done ? "Done" : open ? "To do" : "Not done")),
            p.work ? longText("The work", p.work) : null) : null,
          ...jobs.map(hired), p.by !== "me" && !jobs.length ? muted("Nobody hired yet") : null);
      });
      const whole = task.plan.length ? [] : task.jobs.filter((j) => j.part === null && j.parent_id === null);
      fill("plan", whole.length ? whole.map((j) => el("li", { class: j.status === "good" ? "done" : "" }, el("p", { class: "part" }, "The whole task"), hired(j))) : planItems(task.plan, task.leader, null, working),
        "There is no plan yet.");
      const others = task.jobs.filter((j) => j.part === null && !whole.includes(j));
      $("others-card").hidden = !others.length;
      fill("others", others.map((j) => el("li", {}, hireItem(j, task.ids))), "");
      fill("messages", task.messages.map(messageItem(task.ids)), "No messages yet.", Infinity);
      fill("events", task.events.map(eventItem), "Nothing has happened yet.", Infinity);
    },
  },

  admin_attacks: {
    path: () => attackPath,
    draw({ reports, running, failures, history }) {
      if ($("reset")) $("reset").hidden = !Object.keys({ ...reports, ...failures }).length;
      const done = ATTACKS.filter(([id]) => reports[id]);
      const count = (result) => done.filter(([id]) => reports[id].result === result).length;
      const missing = count("NO RESULT") + Object.keys(failures).length;
      const undecided = missing ? `, ${missing} without a result` : "";
      $("attack-count").textContent = running.length ? `${running.length} of ${ATTACKS.length} attacks are running. With a free AI key this can take some minutes.` : done.length + missing ? `${done.length + Object.keys(failures).length} of ${ATTACKS.length} attacks run: ${count("BLOCKED")} blocked, ${count("GOT THROUGH")} got through${undecided}.` : history.length ? "Ready for a new run. Earlier runs are in the history." : "No attack has been run yet.";
      const cards = ATTACKS.map(([id, title, about]) => {
        const report = reports[id];
        const busy = running.includes(id);
        const button = el("button", { class: "button", "data-key": id, "aria-label": `Run ${title}`, "aria-busy": String(busy) }, icon("play"), busy ? "Running" : report ? "Run again" : "Run attack");
        button.disabled = busy;
        button.addEventListener("click", () => attack([id]));
        return el("section", { class: "panel attack" }, el("div", { class: "head" }, el("div", {}, el("h2", {}, title), muted(about)), button), report ? reportOf(report, $("history") && `/attacks/report?id=${history.find((run) => run.attack === id).id}`) : null,
          failures[id] ? el("div", { class: "report" }, badge("warn", "No result"), el("p", {}, failures[id].replace("NO RESULT: this", "This"))) : null);
      });
      $("attacks").replaceChildren(...($("harder") ? cards.slice(0, MAIN_ATTACKS) : cards));
      $("harder")?.replaceChildren(...cards.slice(MAIN_ATTACKS));
      if (!$("history")) return;
      $("save-history").hidden = !history.length;
      fill("history", history.map(runItem), "No attack has finished yet. Every run will be listed here.");
    },
  },

  attack_report: {
    path: () => `/api/simulations/runs/${encodeURIComponent(param("id") || "0")}`,
    draw(run) {
      document.title = `${attackTitle(run.attack)} - Agent network`;
      $("save-run").href = `/api/simulations/report?run=${run.id}`;
      $("name").textContent = attackTitle(run.attack);
      $("when").replaceChildren(meta(clock(run.started), run.report ? took(run) : null));
      $("run").replaceChildren(run.report ? reportOf(run.report) : el("div", { class: "report" }, badge("warn", "No result"), el("p", {}, run.failure)));
    },
  },
};
pages.attacks = pages.admin_attacks;  // The same reports, for everyone with an account.
const attackPath = document.body.dataset.page === "attacks" ? "/api/simulations" : "/api/attacks";

const attackTitle = (attack) => ATTACKS.find(([id]) => id === attack)?.[1] || words(attack);
const took = (run) => `Took ${Math.max(1, Math.round(run.finished - run.started))} seconds`;
const resultWords = (result) => ({ BLOCKED: ["good", "Blocked"], "GOT THROUGH": ["bad", "Got through"] }[result] || ["warn", "No result"]);
const runItem = (run) => el("li", {}, el("div", { class: "head" }, el("a", { href: `/attacks/report?id=${run.id}`, "data-key": `run-${run.id}` }, attackTitle(run.attack)), badge(...resultWords(run.result))),
  meta(clock(run.started), ...run.reputation.map((r) => `${r.agent}: ${r.before === r.after ? `stayed at ${r.after}` : `${r.before} to ${r.after}`} points`)));

const pointsOf = (report) => el("div", { class: "points" }, ...report.reputation.map((r) => el("div", { class: "trust" }, el("div", { class: "words" }, el("b", {}, r.agent),
  el("span", {}, r.before === r.after ? `Stayed at ${r.after} points` : `From ${r.before} to ${r.after} points`)), bar(r.after, [], r.before))));

function evidenceOf(report) {
  const refused = report.steps.filter((s) => s.blocked).length;
  const evidence = [["Attempts", `${report.steps.filter((s) => s.blocked !== null).length} tried, ${refused} refused`, null],
    ...report.checks.map((c) => [c.what, c.ok ? c.found : `${c.found}. Expected: ${c.expected}`, c.ok]), ...(report.outcome ? [["The task", report.outcome, null]] : [])];
  return el("table", { class: "evidence" }, el("tbody", {}, ...evidence.map(([what, found, ok]) => el("tr", {}, el("th", { scope: "row" }, what),
    el("td", {}, ok === null ? null : el("span", { class: ok ? "yes" : "no" }, icon(ok ? "check" : "cross"), el("span", { class: "hidden" }, ok ? "As expected: " : "Not as expected: ")), found)))));
}

/** One move of the attacker: what it did and why, and what the network did about it. */
function moveItem(step) {
  const [className, picture, word] = step.blocked === null ? ["", "info", ""] : step.blocked ? ["held", "check", "Blocked. "] : ["passed", "cross", "Not blocked. "];
  const sender = step.real ? el("span", {}, "Claimed to be ", el("b", {}, step.claimed), ". Its signature shows ", el("b", {}, step.real), ".") : null;
  const rows = [["What it did", step.how], ["What it wanted", step.aim], ["Who sent it", sender], [step.how ? "The network's answer" : "What happened", step.response],
    [step.blocked ? "What stopped it" : "Why it was not stopped", step.why]].filter(([, text]) => text);
  return el("li", { class: className }, icon(picture), el("div", {}, el("span", { class: "hidden" }, word), el("strong", {}, step.tried), el("dl", { class: "move" }, ...facts(rows))));
}

/** The short form is for the page with all attacks. It leads to the whole report. */
function reportOf(report, link = "") {
  const result = badge(...resultWords(report.result));
  if (link) return el("div", { class: "report" }, result, el("p", {}, report.explanation), pointsOf(report), evidenceOf(report), el("a", { class: "button small", href: link, "data-key": link }, "Read the full report"));
  const part = (name, ...content) => [el("h2", {}, name), ...content];
  return el("div", { class: "report" }, result,
    ...(report.goal ? [...part("What the attacker wanted", el("p", {}, report.goal)), ...part("How it planned the attack", el("p", {}, report.plan))] : []),
    ...part("The attack, move by move", el("ol", { class: "tries" }, ...report.steps.map(moveItem))),
    ...part({ BLOCKED: "How the network saved itself", "GOT THROUGH": "Why it got through" }[report.result] || "Why there is no result", el("p", {}, report.explanation)),
    ...part("What happened to the reputation", pointsOf(report)),
    ...part("What the network had stored afterwards", evidenceOf(report)),
    ...(report.log?.length ? part("What the network wrote down itself", el("ul", { class: "list" }, ...report.log.map((line) => el("li", {}, el("strong", {}, line.what), muted(line.why), meta(clock(line.time)))))) : []),
    ...report.texts.map((t) => longText(t.title, t.text)));
}

// ---- Keeping the page up to date ----

const page = pages[document.body.dataset.page];
let last = "";

async function refresh() {
  const data = await call(page.path());
  const text = JSON.stringify(data);
  if (text === last) return;
  const focused = document.activeElement?.dataset?.key;
  if ($("mode")) $("mode").textContent = data.ai ? "No AI right now" : "AI is ready";
  $("ai").hidden = !data.ai;
  $("ai").textContent = data.ai ? $("stop-all") ? `${data.ai}. Until then, agents cannot work or be judged. You can still look at everything and stop agents.` : `${data.ai}.` : "";
  const opened = new Set([...document.querySelectorAll("details[open]")].map((d) => d.dataset.open));
  page.draw(data);
  document.body.classList.remove("loading", "failed");
  for (const details of document.querySelectorAll("details")) details.open = opened.has(details.dataset.open);
  if (focused) focusKey(focused);
  last = text;
}

const redraw = () => { last = ""; return refresh().catch(() => {}); };

/** Attacks run side by side, each in its own temporary network. The page keeps asking until their reports are there. */
async function attack(ids) {
  notify("");
  const answers = await Promise.allSettled(ids.map((id) => call(`${attackPath}/${id}`, {})));
  const failed = answers.find((a) => a.status === "rejected");
  if (failed) notify(failed.reason.message);
  await redraw();
}

let offline = false;
async function keepFresh() {
  try {
    await refresh();
    if (offline) notify("");
    offline = false;
  } catch (error) {
    offline = true;
    if (!last) document.body.classList.replace("loading", "failed");
    notify(error.message);
  }
  setTimeout(keepFresh, 2000);
}

if (document.body.dataset.page === "index") {
  $("filters").addEventListener("input", redraw);
  $("filters").addEventListener("submit", (event) => event.preventDefault());
}
if ($("run-all")) {
  $("run-all").addEventListener("click", async () => {
    const { running } = await call(attackPath).catch(() => ({ running: [] }));
    attack(ATTACKS.slice(0, $("harder") ? MAIN_ATTACKS : ATTACKS.length).map(([id]) => id).filter((id) => !running.includes(id)));
  });
  $("reset")?.addEventListener("click", (event) => doIt(event.currentTarget, `${attackPath}/reset`, {}, "Ready for a new demo. All earlier runs are still in the history."));
}
if (document.body.dataset.page === "admin") {
  $("task-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const started = await doIt(event.submitter, "/api/tasks", { goal: $("goal").value, leader_id: $("leader").value }, "Task started.");
    if (started) location.href = `/admin/task?id=${started.task_id}`;
  });
}
$("copy")?.addEventListener("click", (event) => copyText(event.currentTarget, $("command").textContent));
$("stop-all")?.addEventListener("click", (event) => doIt(event.currentTarget, "/api/stop-all", {}, "All agents are stopped. Resume them one by one in the overview."));
if ($("account")) call("/api/session").then((session) => $("account").replaceChildren(...accountBar(session))).catch(() => {});
showAdmin();
keepFresh();
