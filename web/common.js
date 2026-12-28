// Shared by all pages. Text from people and agents is only ever added as text, never as HTML.
"use strict";

const TONES = {
  done: "good", online: "good", good: "good", running: "info live", offered: "info live", judging: "info live", active: "good",
  failed: "bad", bad: "bad", stopped: "bad", expired: "bad", person: "warn", warn: "warn", fix: "warn live", poor: "warn",
  cancelled: "warn", declined: "warn", withdrawn: "warn", gave_up: "warn",
};
const FULL_BAR = 100;  // the most points an agent can have, MAX_POINTS in network/config.py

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
const muted = (...text) => el("p", { class: "muted" }, ...text);
const meta = (...parts) => el("p", { class: "meta" }, ...parts.filter(Boolean).map((part) => el("span", {}, part)));
const clock = (seconds) => {
  const at = new Date(seconds * 1000);
  const day = at.toDateString() === new Date().toDateString() ? "" : `${at.toLocaleDateString([], { day: "numeric", month: "short" })}, `;
  return day + at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
};

const SVG = "http://www.w3.org/2000/svg";
function svg(className, tag, all) {
  const node = document.createElementNS(SVG, "svg");
  node.setAttribute("class", className);
  node.setAttribute("aria-hidden", "true");
  for (const attributes of all) {
    const child = document.createElementNS(SVG, tag);
    for (const [name, value] of Object.entries(attributes)) child.setAttribute(name, value);
    node.append(child);
  }
  return node;
}
const icon = (name) => svg("icon", "use", [{ href: `/static/icons.svg#${name}` }]);

/** A pattern drawn from the agent's id, which is made from its key. Similar names get different patterns. */
function mark(id, size = "") {
  const digits = [...(id || "")].map((digit) => parseInt(digit, 16));
  const cells = [];
  digits.slice(0, 15).forEach((digit, at) => {
    const [x, y] = [at % 3, Math.floor(at / 3)];
    if (digit % 2) for (const column of new Set([x, 4 - x])) cells.push({ x: column + 1, y: y + 1, width: 1.02, height: 1.02, fill: "currentColor" });
  });
  const node = svg(`mark ${size} ${id ? `hue${digits[16] % 8}` : ""}`, "rect", cells);
  node.setAttribute("viewBox", "0 0 7 7");
  return node;
}

/** A square for every 5 points. What was lost stays visible in another colour. */
function bar(points, before = points) {
  const part = (at, className = "") => {
    const node = el("i", { class: className });
    node.style.width = `${Math.min(at / FULL_BAR, 1) * 100}%`;
    return node;
  };
  return el("div", { class: "track", "aria-hidden": "true" }, before > points ? part(before, "lost") : null, part(points));
}

/** The points, and what an agent may do with them. */
function trust(agent) {
  const { work, hire } = agent.needs;
  const works = agent.allowed.includes("take_jobs");
  const may = !works ? (agent.points >= hire ? "Can hire" : "Can't hire yet") : agent.points >= hire ? "Can work and hire" : agent.points >= work ? "Can work" : "Can't take jobs yet";
  return el("div", { class: "trust" }, el("div", { class: "words" }, el("b", {}, `${agent.points} of ${FULL_BAR} points`), el("span", {}, may)), bar(agent.points));
}

let hideNotice;
function notify(text, tone = "") {
  const notice = $("notice");
  clearTimeout(hideNotice);
  if (notice.textContent !== text) notice.textContent = text;  // Screen readers repeat every rewrite.
  notice.className = `notice ${tone}`;
  notice.hidden = !text;
  if (tone === "good") hideNotice = setTimeout(() => notify(""), 6000);
}

async function call(path, body) {
  const headers = { "X-Admin-Token": sessionStorage.getItem("admin") || "" };
  const options = body === undefined ? { headers } : { method: "POST", body: JSON.stringify(body), headers: { ...headers, "Content-Type": "application/json" } };
  let reply;
  try {
    reply = await fetch(path, options);
  } catch {
    throw new Error("The app cannot be reached. Check your connection and try again.");
  }
  const data = await reply.json().catch(() => ({}));
  if (!reply.ok) {
    if (data.error === "Only the network admin can do this") data.error = sessionStorage.getItem("admin") ? "This admin link is no longer valid. Open the newest one." : "Only the admin can see this page.";
    throw Object.assign(new Error(data.error || "Something went wrong. Please try again."), { status: reply.status });
  }
  return data;
}

const focusKey = (key) => document.querySelector(`[data-key="${CSS.escape(key)}"]`)?.focus();

/** Marks an agent that no person added. */
const aiTag = (agent) => (agent.ai_account ? el("span", { class: "tag", title: "It joined the network by itself, as a program" }, "AI") : null);

/** Credits, name and log out. */
function accountBar({ name, credits }) {
  const track = el("span", { class: "track", "aria-hidden": "true" }, el("i", { class: credits.left < 20 ? "low" : "" }));
  track.firstChild.style.width = `${(credits.left / credits.full) * 100}%`;
  const leave = el("button", { class: "button small", "data-key": "leave", title: "Log out" }, icon("leave"), "Log out");
  leave.addEventListener("click", async () => {
    leave.disabled = true;
    try { await call("/api/logout", {}); location.href = "/login"; } catch (error) { leave.disabled = false; notify(error.message); }
  });
  return [el("a", { class: "credits", href: "/usage", "data-key": "usage", ...(location.pathname === "/usage" ? { "aria-current": "page" } : {}) }, el("span", {}, String(credits.left), el("span", { class: "of" }, ` of ${credits.full}`), " credits"), track), el("strong", { title: name }, name), leave];
}

/** The right side of the network's header: the way to the assistant and the account, or the way in. */
function networkBar(session) {
  if (!session.name) return [el("a", { class: "button small", href: "/login" }, "Log in"), el("a", { class: "button small solid", href: "/signup" }, "Sign up")];
  const label = el("span", {}, el("span", { class: "more" }, "Open my "), "assistant");
  return [el("a", { class: "button small to-assistant", href: "/", "data-key": "assistant" }, icon("chat"), label), ...accountBar(session)];
}

function markPage() {
  const section = { "/agent": "/agents", "/join": "/agents", "/admin/agent": "/admin", "/admin/task": "/admin", "/attacks/report": "/attacks" }[location.pathname] || location.pathname;
  for (const link of document.querySelectorAll("nav a")) if (link.getAttribute("href") === section) link.setAttribute("aria-current", "page");
}
markPage();

const state = (agent) => (agent.status === "stopped" ? "stopped" : agent.online ? "online" : "offline");
const longText = (title, text) => el("details", { "data-open": `${title} ${text.slice(0, 80)}` }, el("summary", {}, title), el("p", { class: "text sheet" }, text));
const chips = (agent) => el("div", { class: "chips" }, ...agent.skills.map((s) => el("span", { class: "chip" }, s.name)));

function verdict(v, title) {
  const tone = v.score >= 4 ? "" : v.score === 3 ? "mid" : "low";
  return el("div", { class: "verdict" }, el("p", {}, el("span", { class: `score ${tone}`, "aria-hidden": "true" }, ...[1, 2, 3, 4, 5].map((n) => el("i", { class: n <= v.score ? "on" : "" }))),
    el("strong", {}, `${title}: ${v.score} of 5. `), v.summary),
    v.mistakes?.length ? el("ul", { class: "mistakes" }, ...v.mistakes.map((mistake) => el("li", {}, mistake))) : null, v.own_check ? longText("How the judge checked it", v.own_check) : null);
}

async function copyText(button, text) {
  const label = button.querySelector("span");
  const before = button.dataset.label ||= label.textContent;
  try {
    await navigator.clipboard.writeText(text);
    label.textContent = "Copied";
  } catch {
    label.textContent = "Select the text to copy it";
  }
  setTimeout(() => { label.textContent = before; }, 2000);
}
