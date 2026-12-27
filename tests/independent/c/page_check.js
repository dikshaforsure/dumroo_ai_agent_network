// Runs web/app.js against a small fake page and prints what it would have built.
// Usage: node page_check.js <app.js> <page name> <query> < {"path": [status, data], ...}
"use strict";
const fs = require("fs"), vm = require("vm");
const [file, pageName, query] = process.argv.slice(2);
const replies = JSON.parse(fs.readFileSync(0, "utf8"));
const report = { tags: [], attributes: [], text: "", htmlWrites: 0, requests: [], notice: "", title: "", error: "" };
const byId = {};
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.attributes = {}; this.dataset = {}; this.value = ""; this.hidden = false; this.disabled = false; this.className = ""; this._text = ""; report.tags.push(tag); }
  append(...kids) { this.children.push(...kids); }
  replaceChildren(...kids) { this.children = kids; this._text = ""; }
  setAttribute(name, value) { this.attributes[name] = String(value); report.attributes.push([this.tag, name, String(value)]); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  addEventListener() {}
  focus() {}
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map((c) => (c instanceof Node ? c.textContent : String(c))).join("\n"); }
  set innerHTML(_) { report.htmlWrites++; }
  set outerHTML(_) { report.htmlWrites++; }
  insertAdjacentHTML() { report.htmlWrites++; }
}
const html = fs.readFileSync(file.replace(/app\.js$/, `${pageName}.html`), "utf8");
for (const [, id] of html.matchAll(/ id="([^"]+)"/g)) byId[id] = new Node("page");
report.tags = [];
const document = {
  body: { dataset: { page: pageName } }, activeElement: null, title: "",
  getElementById: (id) => byId[id] ?? null, createElement: (tag) => new Node(tag), querySelectorAll: () => [], querySelector: () => null,
  write() { report.htmlWrites++; },
};
const store = {};
const context = vm.createContext({
  document, console, URLSearchParams, setTimeout() {}, CSS: { escape: (x) => x }, history: { replaceState() {} },
  location: { search: query, hash: "", pathname: pageName === "index" ? "/" : `/${pageName}`, href: "" },
  sessionStorage: { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v; } },
  window: { addEventListener() {} },
  fetch: async (path) => { report.requests.push(path); const [status, data] = replies[path] ?? replies["*"]; return { ok: status < 400, status, json: async () => data }; },
});
process.on("unhandledRejection", (e) => { report.error = String(e); });
vm.runInContext(fs.readFileSync(file, "utf8"), context);
setTimeout(() => {
  report.text = Object.entries(byId).map(([id, n]) => `${id}: ${n.textContent}`).join("\n");
  report.notice = byId.notice.hidden ? "" : byId.notice.textContent;
  report.title = document.title;
  report.mode = byId.mode.textContent;
  console.log(JSON.stringify(report));
}, 50);
