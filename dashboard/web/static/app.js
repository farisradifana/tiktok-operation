// HTML governance dashboard (fictional simulation). Pages are JSON view models from /api/page/<slug>; this script
// draws them. Text is always written with textContent; the only innerHTML is the table markup that the server builds
// with every value escaped (dashboard/components/tables.py). Filters and page settings live in the URL.
"use strict";

const PRESETS_DEFAULT = "90D";
const MULTI = ["cats", "vtypes", "risk", "inv_status", "teams"];
const FILTER_KEYS = ["period", "from", "to", "seller", ...MULTI];
const MULTI_NAMES = { cats: "Product category", vtypes: "Violation type", risk: "Risk category",
  inv_status: "Investigation status", teams: "Team" };
const SELLER_RE = /^S\d{5}$/;
const POST_HEADERS = { "Content-Type": "application/json", "X-Requested-With": "tt-dashboard" };

const ICONS = {
  dashboard: "M4 4h7v7H4zM13 4h7v4h-7zM13 10h7v10h-7zM4 13h7v7H4z",
  person_alert: "M9 8a3 3 0 1 0 6 0a3 3 0 1 0-6 0M4 20c0-3.2 3.6-5 8-5c1.4 0 2.7.2 3.8.5M19 14v3M19 20h.01",
  inventory_2: "M4 8h16v12H4zM3 4h18v4H3zM10 12h4",
  manage_search: "M4 6h7M4 11h5M4 16h6M15.5 13.5m-3.5 0a3.5 3.5 0 1 0 7 0a3.5 3.5 0 1 0-7 0M18 16l3 3",
  speed: "M4 17a8 8 0 1 1 16 0M12 17l4-5M12 17h.01",
  smart_toy: "M6 8h12v11H6zM12 4v4M9.5 13h.01M14.5 13h.01M9 16h6M3 12v3M21 12v3",
  forum: "M4 5h12v9H8l-4 3zM9 17h7l4 3V9h-2",
  how_to_reg: "M9 8a3 3 0 1 0 6 0a3 3 0 1 0-6 0M4 20c0-3 3-5 7-5M14 18l2 2 4-4",
  account_tree: "M4 4h6v5H4zM14 15h6v5h-6zM14 4h6v5h-6zM7 9v8.5h7M10 6.5h4",
  check: "M5 12l5 5 9-10", inbox: "M4 13l2.5-8h11l2.5 8v6H4zM4 13h5l1 2h4l1-2h5",
  hub: "M12 12m-2.5 0a2.5 2.5 0 1 0 5 0a2.5 2.5 0 1 0-5 0M12 4v5.5M12 14.5V20M5 8l5 2.8M19 8l-5 2.8M5 16l5-2.8M19 16l-5-2.8",
  menu: "M4 7h16M4 12h16M4 17h16", system: "M3 5h18v11H3zM8 20h8M12 16v4",
  sun: "M12 12m-4 0a4 4 0 1 0 8 0a4 4 0 1 0-8 0M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4",
  moon: "M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z", arrow: "M5 12h14M13 6l6 6-6 6",
  warning: "M12 4l9 16H3zM12 10v4M12 17h.01", error: "M12 12m-9 0a9 9 0 1 0 18 0a9 9 0 1 0-18 0M12 7.5v5.5M12 16.5h.01",
  cloud_off: "M7 18h10a4 4 0 0 0 .5-8A6 6 0 0 0 6.2 9 4.5 4.5 0 0 0 7 18zM4 4l16 16", send: "M4 12l16-8-6 16-2.5-6.5z",
  add: "M12 5v14M5 12h14", filter: "M4 5h16l-6 7v6l-4 2v-8z", refresh: "M20 12a8 8 0 1 1-2.3-5.7M20 4v5h-5",
  person: "M9 8a3 3 0 1 0 6 0a3 3 0 1 0-6 0M5 20c0-3.3 3.1-5 7-5s7 1.7 7 5", gavel: "M14 4l6 6M11 7l6 6M8 10l6-6M4 20l7-7M3 21h8",
  menu_book: "M4 5h6a2 2 0 0 1 2 2v13a2 2 0 0 0-2-2H4zM20 5h-6a2 2 0 0 0-2 2v13a2 2 0 0 1 2-2h6z",
  troubleshoot: "M10 10m-6 0a6 6 0 1 0 12 0a6 6 0 1 0-12 0M14.5 14.5L20 20M7 10h1.5l1-2 1.5 4 1-2H13",
  summarize: "M5 4h14v16H5zM8 8h8M8 12h8M8 16h5",
};

// ---- DOM helpers --------------------------------------------------------------------------------------------------

function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (k === "style") n.setAttribute("style", v);
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) if (c !== null && c !== undefined && c !== false) n.append(c instanceof Node ? c : String(c));
  return n;
}

function icon(name, cls) {
  const ns = "http://www.w3.org/2000/svg";
  const s = document.createElementNS(ns, "svg");
  s.setAttribute("viewBox", "0 0 24 24");
  s.setAttribute("class", "icon" + (cls ? " " + cls : ""));
  s.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(ns, "path");
  p.setAttribute("d", ICONS[name] || ICONS.inbox);
  s.append(p);
  return s;
}

function tip(text) {
  return text ? el("span", { class: "tip", title: text, tabindex: "0", "aria-label": text, role: "img" }, "?") : null;
}

// ---- state ----------------------------------------------------------------------------------------------------------

const S = { opts: null, pages: {}, slug: "overview", abort: null, charts: new Set(), first: true };

function slugFromPath() {
  const s = location.pathname.replace(/^\/+|\/+$/g, "") || "overview";
  return S.pages[s] ? s : "overview";
}

function params() { return new URLSearchParams(location.search); }

function filterQuery(p, applies) {
  const out = new URLSearchParams();
  for (const k of FILTER_KEYS) {
    const v = p.get(k);
    if (!v) continue;
    if ((k === "seller" || MULTI.includes(k)) && applies && !applies.includes(k)) continue;
    out.set(k, v);
  }
  return out;
}

function go(slug, p, push = true) {
  const q = p.toString();
  const url = "/" + (slug === "overview" ? "" : slug) + (q ? "?" + q : "");
  if (push) history.pushState({}, "", url); else history.replaceState({}, "", url);
  render();
}

function setParam(key, value, extra) {
  const p = params();
  if (value === null || value === undefined || value === "" || (Array.isArray(value) && !value.length)) p.delete(key);
  else p.set(key, Array.isArray(value) ? value.join(",") : value);
  for (const [k, v] of Object.entries(extra || {})) { if (v === null) p.delete(k); else p.set(k, v); }
  go(S.slug, p, true);
}

// ---- theme ----------------------------------------------------------------------------------------------------------

function themeMode() { return document.documentElement.getAttribute("data-theme") || "system"; }
function isDark() {
  const m = themeMode();
  return m === "dark" || (m === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
}
function paintThemeButton() {
  const b = document.getElementById("theme");
  const m = themeMode();
  const name = { system: "System", light: "Light", dark: "Dark" }[m];
  b.replaceChildren(icon({ system: "system", light: "sun", dark: "moon" }[m]));
  b.setAttribute("aria-label", `Theme: ${name}. Change theme`);
  b.title = `Theme: ${name}`;
}
function cycleTheme() {
  const next = { system: "light", light: "dark", dark: "system" }[themeMode()];
  if (next === "system") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", next);
  try { if (next === "system") localStorage.removeItem("tt-theme"); else localStorage.setItem("tt-theme", next); } catch (e) { /* ignore */ }
  paintThemeButton();
  restyleCharts();
}

function chartColors() {
  return isDark() ? { ink: "#C9C9CF", muted: "#8A8A94" } : { ink: "#3A3B45", muted: "#6B6B74" };
}
function themed(layout) {
  const c = chartColors();
  const l = JSON.parse(JSON.stringify(layout || {}));
  l.font = Object.assign({}, l.font, { color: c.ink });
  if (l.legend) l.legend.font = Object.assign({}, l.legend.font, { color: c.ink });
  for (const k of Object.keys(l)) {
    if (/^[xy]axis\d*$/.test(k)) {
      l[k].tickfont = Object.assign({}, l[k].tickfont, { color: c.muted });
      if (l[k].title && typeof l[k].title === "object") l[k].title.font = Object.assign({}, l[k].title.font, { color: c.muted });
    }
  }
  l.autosize = true;
  delete l.width;
  return l;
}
function restyleCharts() {
  for (const n of [...S.charts]) {
    if (!n.isConnected) { S.charts.delete(n); continue; }
    if (n._base) Plotly.relayout(n, themed(n._base));
  }
}

// ---- boot -----------------------------------------------------------------------------------------------------------

async function boot() {
  paintThemeButton();
  document.getElementById("theme").addEventListener("click", cycleTheme);
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (themeMode() === "system") restyleCharts(); });
  const menu = document.getElementById("menu");
  menu.append(icon("menu"));
  menu.addEventListener("click", () => {
    const open = document.getElementById("shell").classList.toggle("open");
    menu.setAttribute("aria-expanded", String(open));
  });
  window.addEventListener("popstate", render);
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".multi")) document.querySelectorAll(".multi .menu").forEach((m) => { m.hidden = true; });
  });
  try {
    const r = await fetch("/api/options");
    if (!r.ok) throw new Error(String(r.status));
    S.opts = await r.json();
  } catch (e) {
    document.getElementById("title").textContent = "Data unavailable";
    showError(document.getElementById("blocks"), "Data unavailable", "The read-only database did not answer. Retry in a moment.", true);
    return;
  }
  for (const p of S.opts.pages) S.pages[p.slug] = p;
  const d = new Date(S.opts.as_of + "T00:00:00");
  document.getElementById("foot").textContent =
    `Data date ${d.getDate()} ${d.toLocaleString("en-GB", { month: "short" })} ${d.getFullYear()} · batch ${S.opts.etl_batch_id || "—"}`;
  render();
}

// ---- sidebar --------------------------------------------------------------------------------------------------------

function renderNav() {
  const nav = document.getElementById("nav");
  nav.replaceChildren();
  const groups = {};
  for (const p of S.opts.pages) (groups[p.group] = groups[p.group] || []).push(p);
  const p = params();
  for (const [g, pages] of Object.entries(groups)) {
    nav.append(el("h2", { text: g }));
    for (const pg of pages) {
      const q = filterQuery(p, null).toString();
      const href = "/" + (pg.slug === "overview" ? "" : pg.slug) + (q ? "?" + q : "");
      nav.append(el("a", { href, "aria-current": pg.slug === S.slug ? "page" : null, onclick: (e) => {
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
        e.preventDefault();
        document.getElementById("shell").classList.remove("open");
        go(pg.slug, filterQuery(params(), null));
      } }, icon(pg.icon), pg.title));
    }
  }
}

function segmented(name, options, value, onPick, hidden) {
  const wrap = el("div", { class: "seg", role: "group", "aria-label": name });
  for (const [v, lab] of options) {
    wrap.append(el("button", { type: "button", "aria-pressed": String(v === value), text: lab, onclick: () => { if (v !== value) onPick(v); } }));
  }
  return hidden ? wrap : el("div", { class: "field" }, el("span", { class: "lab", text: name }), wrap);
}

function multiselect(key, name, options, values) {
  const id = "ms_" + key;
  const label = (v) => (options.find((o) => o[0] === v) || [v, v])[1];
  const summary = values.length ? el("span", { text: values.length > 2 ? `${values.length} selected` : values.map(label).join(", ") })
    : el("span", { class: "ph", text: "All" });
  const menu = el("div", { class: "menu", id, role: "group", "aria-label": name, hidden: true });
  const sel = new Set(values);
  for (const [v, lab] of options) {
    menu.append(el("label", {}, el("input", { type: "checkbox", value: v, checked: sel.has(v), onchange: (e) => {
      if (e.target.checked) sel.add(v); else sel.delete(v);
      setParam(key, [...sel]);
    } }), lab));
  }
  const btn = el("button", { type: "button", "aria-expanded": "false", "aria-controls": id, onclick: (e) => {
    e.stopPropagation();
    const open = menu.hidden;
    document.querySelectorAll(".multi .menu").forEach((m) => { m.hidden = true; });
    menu.hidden = !open;
    btn.setAttribute("aria-expanded", String(open));
  } }, summary, el("span", { "aria-hidden": "true", text: "▾" }));
  return el("div", { class: "field" }, el("span", { class: "lab", id: id + "_l", text: name }),
    el("div", { class: "multi", "aria-labelledby": id + "_l" }, btn, menu));
}

function renderFilters() {
  const box = document.getElementById("filters");
  const applies = S.pages[S.slug].applies;
  const p = params();
  const period = p.get("period") || PRESETS_DEFAULT;
  box.replaceChildren(el("h2", { text: "Filters" }));
  box.append(segmented("Period", S.opts.presets.map((x) => [x, x]), period, (v) => setParam("period", v === PRESETS_DEFAULT ? null : v,
    v === "Custom" ? {} : { from: null, to: null })));
  if (period === "Custom") {
    const asOf = S.opts.as_of, start = S.opts.data_start;
    const from = p.get("from") || asOf.slice(0, 8) + "01", to = p.get("to") || asOf;
    const upd = () => {
      const a = box.querySelector("#f_from").value, b = box.querySelector("#f_to").value;
      if (a && b && a <= b) setParam("from", a, { to: b });
    };
    box.append(el("div", { class: "field" }, el("span", { class: "lab", text: "Dates" }), el("div", { class: "dates" },
      el("input", { type: "date", id: "f_from", "aria-label": "From", min: start, max: asOf, value: from, onchange: upd }),
      el("input", { type: "date", id: "f_to", "aria-label": "To", min: start, max: asOf, value: to, onchange: upd }))));
  }
  if (applies.includes("seller")) {
    const err = el("span", { class: "err", role: "alert" });
    const input = el("input", { type: "text", id: "f_seller", maxlength: "6", placeholder: "S00025", autocomplete: "off",
      value: p.get("seller") || "", title: "Focus every chart on one seller." });
    const apply = () => {
      const v = input.value.trim().toUpperCase();
      if (v && !SELLER_RE.test(v)) { err.textContent = "Use a seller ID like S00025"; return; }
      err.textContent = "";
      if (v !== (params().get("seller") || "")) setParam("seller", v || null);
    };
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") apply(); });
    input.addEventListener("change", apply);
    box.append(el("div", { class: "field" }, el("label", { for: "f_seller", text: "Seller ID" }), input, err));
  }
  for (const k of MULTI) {
    if (!applies.includes(k)) continue;
    const vals = (p.get(k) || "").split(",").filter(Boolean);
    box.append(multiselect(k, MULTI_NAMES[k], S.opts.lists[k], vals));
  }
  box.append(el("button", { class: "btn", type: "button", onclick: () => go(S.slug, pageArgsOnly(params())) }, icon("refresh"), "Reset filters"));
}

function pageArgsOnly(p) {
  const out = new URLSearchParams();
  for (const [k, v] of p.entries()) if (!FILTER_KEYS.includes(k)) out.set(k, v);
  return out;
}

// ---- page ---------------------------------------------------------------------------------------------------------

async function render() {
  S.slug = slugFromPath();
  const page = S.pages[S.slug];
  renderNav();
  renderFilters();
  document.title = `${page.title} · Governance dashboard (fictional simulation)`;
  const blocks = document.getElementById("blocks");
  if (S.abort) S.abort.abort();
  S.abort = new AbortController();
  if (blocks.childElementCount && blocks.dataset.slug === S.slug) blocks.classList.add("stale");
  else {
    document.getElementById("title").textContent = page.title;
    document.getElementById("caption").textContent = "";
    blocks.replaceChildren(skeleton());
  }
  blocks.dataset.slug = S.slug;
  let data;
  try {
    const r = await fetch(`/api/page/${S.slug}${location.search}`, { signal: S.abort.signal });
    data = await r.json().catch(() => ({}));
    if (!r.ok) {
      blocks.classList.remove("stale");
      blocks.replaceChildren();
      if (r.status === 400) showError(blocks, "Filter not valid", data.detail || "Check the filters.", false);
      else showError(blocks, "Data unavailable", data.detail || "The read-only database did not answer. Retry in a moment.", true);
      return;
    }
  } catch (e) {
    if (e.name === "AbortError") return;
    blocks.classList.remove("stale");
    blocks.replaceChildren();
    showError(blocks, "Data unavailable", "The dashboard server did not answer. Retry in a moment.", true);
    return;
  }
  S.charts.forEach((n) => { if (n.isConnected) Plotly.purge(n); });
  S.charts.clear();
  const title = document.getElementById("title");
  title.replaceChildren(data.title, el("span", { class: "q", title: data.question, "aria-label": data.question, role: "img" }, "?"));
  document.getElementById("caption").textContent = data.caption || "";
  blocks.classList.remove("stale");
  blocks.replaceChildren(...data.blocks.map(renderBlock).filter(Boolean));
  if (S.first) S.first = false; else window.scrollTo({ top: 0 });
}

function skeleton() {
  return el("div", { class: "blocks", "aria-label": "Loading", role: "status" },
    el("div", { class: "kpis", style: "--cols:4" }, ...[0, 1, 2, 3].map(() => el("div", { class: "skel", style: "height:112px" }))),
    el("div", { class: "skel", style: "height:340px" }),
    el("div", { class: "row", style: "--tpl:1fr 1fr" }, el("div", { class: "skel", style: "height:300px" }), el("div", { class: "skel", style: "height:300px" })));
}

function showError(box, title, text, retry) {
  box.append(el("div", { class: "card" }, el("div", { class: "alert-box", role: "alert" }, icon("cloud_off"),
    el("div", {}, el("h3", { text: title }), el("p", { text })),
  ), retry ? el("div", {}, el("button", { class: "btn", type: "button", onclick: () => location.reload() }, icon("refresh"), "Retry")) : null));
}

// ---- blocks -----------------------------------------------------------------------------------------------------------

function renderBlock(b) {
  switch (b.kind) {
    case "kpis": return el("div", { class: "kpis", style: `--cols:${b.cols}` }, ...b.items.map(kpiTile));
    case "row": return el("div", { class: "row", style: `--tpl:${b.widths.map((w) => w + "fr").join(" ")}` }, ...b.items.map(renderBlock));
    case "card": return card(b);
    case "slot": return slot(b);
    case "chat": return chat(b);
    case "review_form": return el("div", { id: "slot_" + b.id, "data-form": JSON.stringify(b) });
    default: return renderEl(b);
  }
}

function kpiTile(k) {
  const n = el("div", { class: "kpi" }, el("div", { class: "name" }, el("span", { text: k.name }), tip(k.help)),
    el("div", { class: "val", text: k.value }));
  if (k.delta) {
    const arrow = k.delta.arrow === "up" ? "▲" : k.delta.arrow === "down" ? "▼" : "";
    n.append(el("span", { class: `delta ${k.delta.tone}` }, arrow ? el("span", { "aria-hidden": "true", text: arrow }) : null,
      k.delta.text, k.delta.note ? el("span", { class: "note", text: k.delta.note }) : null));
  }
  return n;
}

function card(b) {
  const n = el("section", { class: "card" + (b.centre ? " centre" : ""), id: b.id ? "card_" + b.id : null },
    el("header", {}, el("h2", { text: b.title }), tip(b.help)));
  if (b.caption) n.append(el("p", { class: "caption", text: b.caption }));
  for (const e of b.body) { const x = renderEl(e); if (x) n.append(x); }
  return n;
}

function slot(b) {
  const n = el("div", { id: "slot_" + b.id, class: "slot" });
  if (b.blocks && b.blocks.length) n.append(...b.blocks.map(renderBlock));
  return n;
}

function renderEl(e) {
  switch (e.kind) {
    case "figure": return figure(e);
    case "table": return table(e);
    case "empty": return el("div", { class: "empty" }, icon(e.icon === "check" ? "check" : e.icon === "hub" ? "hub" : "inbox"), el("span", { text: e.text }));
    case "note": return el("p", { class: "note" }, e.strong ? el("b", { text: e.strong }) : null, e.strong ? " · " : null, e.text);
    case "error": return el("div", { class: "alert-box", role: "alert" }, icon("cloud_off"), el("div", {}, el("h3", { text: e.title }), el("p", { text: e.text })));
    case "alerts": return alerts(e);
    case "tiles": return el("div", { class: "tiles", style: `--cols:${e.cols}` }, ...e.items.map((t) =>
      el("div", { class: "tile" }, el("div", { class: "name" }, el("span", { text: t.name })), el("div", { class: "val", text: t.value }),
        t.help ? el("div", { class: "sub", text: t.help }) : null)));
    case "badges": return el("div", { class: "badges" }, ...e.items.map((x) => el("span", { class: "chip " + x.tone, text: x.text })));
    case "cols": return el("div", { class: "cols", style: `--tpl:${e.widths.map((w) => w + "fr").join(" ")}` },
      ...e.items.map((part) => el("div", {}, ...part.map(renderEl).filter(Boolean))));
    case "slot": return slot(e);
    case "button": return el("div", {}, el("button", { class: "btn", type: "button", onclick: () => {
      for (const [k, v] of Object.entries(e.set)) setParam(k, v);
    } }, icon("filter"), e.text));
    case "control": return control(e);
    case "controls": return el("div", { class: "controls" }, ...e.items.map(control));
    case "code": return el("details", { class: "code" }, el("summary", { text: e.title }), el("pre", {}, el("code", { text: e.text })));
    case "graph": return graph(e);
    case "card": return card(e);
    default: return null;
  }
}

function alerts(e) {
  return el("div", { class: "alerts" }, ...e.items.map((a) => el("div", { class: "alert" },
    el("span", { class: "chip " + (a.level === "critical" ? "red" : "orange") }, icon(a.level === "critical" ? "error" : "warning"), a.value),
    el("span", { class: "title" }, el("span", { text: a.title }), tip(a.rule)),
    el("a", { href: "/" + a.page + location.search, onclick: (ev) => { ev.preventDefault(); go(a.page, filterQuery(params(), null)); } },
      a.action, icon("arrow")))));
}

function control(e) {
  const p = params();
  const pick = (v) => {
    const extra = {};
    if (e.param === "base") { extra.metric = null; extra.dim = null; }
    setParam(e.param, v, extra);
  };
  if (e.type === "segmented") {
    const s = segmented(e.name, e.options, e.value, pick, e.hidden_label);
    return el("div", { class: "ctl-seg" }, s);
  }
  const id = "c_" + e.param;
  if (e.type === "select") {
    const s = el("select", { id, onchange: (ev) => pick(ev.target.value) },
      ...e.options.map(([v, lab]) => el("option", { value: v, selected: v === e.value, text: lab })));
    return el("div", { class: "field" }, el("label", { for: id, text: e.name }), s);
  }
  const err = el("span", { class: "err", role: "alert" });
  const input = el("input", { type: "text", id, value: e.value || p.get(e.param) || "", maxlength: e.max_chars || null, title: e.help || null,
    autocomplete: "off" });
  const apply = () => {
    const v = input.value.trim().toUpperCase();
    if (e.param === "kg" && v && !SELLER_RE.test(v)) { err.textContent = "Use a seller ID like S00025"; return; }
    err.textContent = "";
    pick(v);
  };
  input.addEventListener("keydown", (ev) => { if (ev.key === "Enter") apply(); });
  input.addEventListener("change", apply);
  return el("div", { class: "controls" }, el("div", { class: "field" }, el("label", { for: id, text: e.name }), input, err));
}

// ---- charts -----------------------------------------------------------------------------------------------------------

function figure(e) {
  const n = el("div", { class: "fig" + (e.click ? " clickable" : ""), role: "img", "aria-label": e.alt, style: `height:${e.height}px` });
  n._base = e.fig.layout;
  S.charts.add(n);
  requestAnimationFrame(() => {
    if (!window.Plotly) { n.textContent = e.alt; return; }
    Plotly.newPlot(n, e.fig.data, themed(e.fig.layout), { displayModeBar: false, responsive: true, displaylogo: false })
      .then(() => {
        if (!e.click) return;
        n.on("plotly_click", (ev) => {
          const pt = ev && ev.points && ev.points[0];
          if (!pt) return;
          const value = String(pt.y !== undefined && typeof pt.x === "number" ? pt.y : pt.x);
          onChartClick(e.click, value, n);
        });
      });
  });
  return n;
}

function onChartClick(click, value, node) {
  if (click.filter) {
    const opts = S.opts.lists[click.filter] || [];
    const hit = opts.find((o) => o[1] === value || o[0] === value);
    if (!hit) return;
    const box = node.parentElement;
    let b = box.querySelector(":scope > .filter-to");
    if (b) b.remove();
    box.append(el("div", { class: "filter-to" }, el("button", { class: "btn", type: "button", onclick: () => setParam(click.filter, [hit[0]]) },
      icon("filter"), `Filter to ${hit[1]}`)));
    return;
  }
  if (click.drill) drill(click.drill, value, click.slot);
}

async function drill(name, value, slotId) {
  const box = document.getElementById("slot_" + slotId);
  if (!box) return;
  box.replaceChildren(el("div", { class: "working" }, el("span", { class: "dots" }, el("i"), el("i"), el("i")), "Loading"));
  const q = new URLSearchParams(location.search);
  q.set("value", value);
  try {
    const r = await fetch(`/api/drill/${S.slug}/${name}?${q}`);
    const d = await r.json();
    if (!r.ok) throw new Error(d.detail || "failed");
    box.replaceChildren(...d.blocks.map(renderBlock).filter(Boolean));
    box.scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (e) {
    box.replaceChildren(renderEl({ kind: "error", title: "Data unavailable", text: "The details could not be loaded. Retry in a moment." }));
  }
}

// ---- tables -----------------------------------------------------------------------------------------------------------

function table(e) {
  const wrap = el("div");
  wrap.innerHTML = e.html; // escaped server-side (dashboard/components/tables.py)
  const t = wrap.firstElementChild;
  if (!e.select) return t;
  t.classList.add("selectable");
  const rows = [...t.querySelectorAll("tbody tr")];
  rows.forEach((tr, i) => {
    tr.tabIndex = 0;
    tr.setAttribute("aria-selected", "false");
    const pick = () => {
      rows.forEach((r) => r.setAttribute("aria-selected", "false"));
      tr.setAttribute("aria-selected", "true");
      const rec = e.rows[i];
      if (e.select.form === "review") reviewForm(rec, e.select.slot);
      else if (e.select.drill) drill(e.select.drill, String(Object.values(rec)[0]), e.select.slot);
    };
    tr.addEventListener("click", pick);
    tr.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); pick(); } });
  });
  t.querySelector("table").setAttribute("role", "grid");
  return t;
}

// ---- graphs (layout from dashboard/web/graph.py) ----------------------------------------------------------------------

function graph(g) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${g.width} ${g.height}`);
  svg.setAttribute("width", g.width);
  svg.setAttribute("height", g.height);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", g.alt);
  const mk = (tag, attrs) => { const n = document.createElementNS(ns, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); return n; };
  const defs = mk("defs", {});
  const marker = mk("marker", { id: "arr", viewBox: "0 0 10 10", refX: "9", refY: "5", markerWidth: "7", markerHeight: "7", orient: "auto-start-reverse" });
  const head = mk("path", { d: "M0 0L10 5L0 10z" });
  head.setAttribute("style", "fill: var(--muted); stroke: none");
  marker.append(head);
  defs.append(marker);
  svg.append(defs);
  for (const e of g.edges) {
    const p = mk("path", { d: e.d, "marker-end": "url(#arr)" });
    if (e.dashed) p.setAttribute("class", "dash");
    svg.append(p);
  }
  for (const e of g.edges) {
    if (!e.label) continue;
    const t = mk("text", { x: e.lx, y: e.ly - 3, "text-anchor": "middle", class: "elabel" });
    t.textContent = e.label;
    svg.append(t);
  }
  for (const n of g.nodes) {
    const r = mk("rect", { x: n.x, y: n.y, width: n.w, height: n.h, rx: 8 });
    r.setAttribute("style", `fill:${n.fill};stroke:${n.stroke};stroke-width:1.2`);
    svg.append(r);
    n.lines.forEach((line, i) => {
      const t = mk("text", { x: n.x + n.w / 2, y: n.y + 9 + 15 * (i + 0.75), "text-anchor": "middle" });
      if (n.color) t.setAttribute("style", `fill:${n.color};font-weight:600`);
      t.textContent = line;
      svg.append(t);
    });
  }
  return el("div", { class: "graph" }, svg);
}

// ---- human review -----------------------------------------------------------------------------------------------------

function reviewForm(rec, slotId) {
  const box = document.getElementById("slot_" + slotId);
  if (!box) return;
  const spec = JSON.parse(box.dataset.form);
  const lab = (list, v) => (list.find((x) => x[0] === v) || [v, v || "—"])[1];
  const id = rec.review_id;
  let decision = "approved";
  const decWrap = el("div");
  const paintDec = () => decWrap.replaceChildren(segmented("Decision", spec.decisions, decision, (v) => { decision = v; paintDec(); }));
  paintDec();
  const final = el("select", { id: "rf_final" }, ...spec.actions.map(([v, l]) => el("option", { value: v, text: l })));
  const who = el("input", { type: "text", id: "rf_who", maxlength: "80", autocomplete: "name", required: true });
  const fb = el("textarea", { id: "rf_fb", maxlength: "2000", rows: "3" });
  const out = el("div", { "aria-live": "polite" });
  const submit = el("button", { class: "btn primary", type: "submit" }, icon("how_to_reg"), "Record decision");
  const form = el("form", { class: "form", onsubmit: async (ev) => {
    ev.preventDefault();
    out.replaceChildren();
    const name = who.value.trim();
    if (name.length < 2) { out.append(renderEl({ kind: "error", title: "Not recorded", text: "Reviewer needs 2 to 80 characters." })); return; }
    submit.disabled = true;
    try {
      const r = await fetch(`/api/reviews/${encodeURIComponent(id)}/decision`, { method: "POST", headers: POST_HEADERS,
        body: JSON.stringify({ decision, final_action: decision === "approved" ? null : final.value, reviewer: name, feedback: fb.value }) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) {
        out.append(renderEl({ kind: "error", title: r.status === 502 ? "Not recorded" : `Not recorded (${d.status || r.status})`, text: d.detail || "Request refused." }));
        submit.disabled = false;
        return;
      }
      form.replaceWith(el("div", { class: "alert-box ok", role: "status" }, icon("check"), el("div", {},
        el("h3", { text: `${d.status_label}: final action ${d.final_action_label}` }), el("p", { text: "Nothing is executed automatically." }))),
      el("div", {}, el("button", { class: "btn", type: "button", onclick: render }, icon("refresh"), "Refresh queue")));
    } catch (e) {
      out.append(renderEl({ kind: "error", title: "Not recorded", text: "The dashboard server did not answer." }));
      submit.disabled = false;
    }
  } },
  decWrap,
  el("div", { class: "grid2" },
    el("div", { class: "field" }, el("label", { for: "rf_final", text: "Final action" }), final,
      el("span", { class: "lab", style: "font-size:12px", text: "Used for Modified (required) and Rejected. Approved applies the recommended action." })),
    el("div", { class: "field" }, el("label", { for: "rf_who", text: "Reviewer" }), who)),
  el("div", { class: "field" }, el("label", { for: "rf_fb", text: "Feedback" }), fb),
  el("div", {}, submit), out);
  const severe = spec.severe.includes(rec.recommended_action);
  box.replaceChildren(el("section", { class: "card" },
    el("header", {}, el("h2", { text: `Review ${id} · ${rec.seller_id || "no seller"}` })),
    el("div", { class: "badges" }, el("span", { class: "chip " + (severe ? "red" : "orange") }, icon("gavel"), lab(spec.actions, rec.recommended_action)),
      el("span", { class: "chip gray", text: `Priority ${rec.review_priority}` }),
      rec.risk_category ? el("span", { class: "chip gray", text: `Risk ${rec.risk_category}` }) : null),
    el("div", { class: "qa" }, el("h3", { text: "Question" }), el("p", { text: rec.input_text || "—" })),
    el("div", { class: "qa" }, el("h3", { text: "AI rationale" }), el("p", { text: rec.rationale || "—" })),
    form));
  box.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

// ---- chat -------------------------------------------------------------------------------------------------------------

function chatState() {
  try { return JSON.parse(sessionStorage.getItem("tt-chat")) || { sid: null, msgs: [] }; } catch (e) { return { sid: null, msgs: [] }; }
}
function saveChat(s) { try { sessionStorage.setItem("tt-chat", JSON.stringify(s)); } catch (e) { /* ignore */ } }

function chat(b) {
  const st = chatState();
  const msgs = el("div", { class: "msgs" });
  const status = el("div", { "aria-live": "polite" });
  const input = el("textarea", { rows: "1", maxlength: String(b.max_chars), placeholder: b.placeholder, "aria-label": b.placeholder });
  const sendBtn = el("button", { class: "icon-btn", type: "submit", "aria-label": "Send" }, icon("send"));
  const newBtn = el("button", { class: "btn ghost", type: "button", disabled: !st.msgs.length, onclick: () => {
    saveChat({ sid: null, msgs: [] });
    render();
  } }, icon("add"), "New conversation");
  const pills = el("div", { class: "pills", role: "group", "aria-label": "Try asking" }, ...b.suggestions.map((s) =>
    el("button", { class: "pill", type: "button", onclick: () => send(s.question) }, icon(s.icon), s.label)));
  const paint = () => {
    msgs.replaceChildren(...st.msgs.map(message));
    pills.hidden = st.msgs.length > 0;
    newBtn.disabled = !st.msgs.length;
  };
  const grow = () => { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 180) + "px"; };
  input.addEventListener("input", grow);
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });

  async function send(q) {
    q = (q || "").trim();
    if (q.length < 2 || sendBtn.disabled) return;
    status.replaceChildren();
    sendBtn.disabled = true;
    input.disabled = true;
    pills.hidden = true;
    if (!st.sid) {
      try { st.sid = (await (await fetch("/api/session")).json()).session_id; } catch (e) { st.sid = null; }
    }
    st.msgs.push({ role: "user", text: q });
    paint();
    const wait = el("div", { class: "msg bot" }, el("span", { class: "av" }, icon("hub")),
      el("div", { class: "working", role: "status" }, el("span", { class: "dots" }, el("i"), el("i"), el("i")), "Agents working"));
    msgs.append(wait);
    wait.scrollIntoView({ behavior: "smooth", block: "end" });
    input.value = "";
    grow();
    try {
      const r = await fetch("/api/ask", { method: "POST", headers: POST_HEADERS, body: JSON.stringify({ question: q, session_id: st.sid || "" }) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) {
        st.msgs.pop();
        input.value = q;
        if (r.status === 429) status.append(el("div", { class: "alert-box warn", role: "alert" }, icon("warning"), el("div", {}, el("p", { text: d.detail }))));
        else status.append(el("div", { class: "alert-box", role: "alert" }, icon("cloud_off"), el("div", {},
          el("h3", { text: "No answer" }), el("p", { text: d.detail || "The agents did not answer." }), d.hint ? el("p", { text: d.hint }) : null)));
      } else {
        st.msgs.push({ role: "bot", text: d.text, review_id: d.review_id, audit_logged: d.audit_logged, details: d.details });
      }
    } catch (e) {
      st.msgs.pop();
      input.value = q;
      status.append(renderEl({ kind: "error", title: "No answer", text: "The dashboard server did not answer." }));
    }
    saveChat(st);
    paint();
    sendBtn.disabled = false;
    input.disabled = false;
    input.focus();
  }
  const form = el("form", { class: "ask", onsubmit: (e) => { e.preventDefault(); send(input.value); } }, input, sendBtn);
  paint();
  return el("div", { class: "chat" }, el("div", { class: "chat-bar" }, newBtn), pills, msgs, status, form);
}

function message(m) {
  if (m.role === "user") {
    return el("div", { class: "msg user" }, el("span", { class: "av" }, icon("person")), el("div", { class: "body" }, el("p", { text: m.text })));
  }
  const body = el("div", { class: "body" }, markdown(m.text));
  if (m.review_id) {
    body.append(el("a", { href: "/human-review", onclick: (e) => { e.preventDefault(); go("human-review", filterQuery(params(), null)); } },
      icon("how_to_reg"), ` Review #${m.review_id} waits for a human decision`));
  }
  const d = m.details;
  if (!d) {
    if (m.audit_logged === false) body.append(el("div", { class: "warn-line" }, icon("warning"), " Not recorded in the audit log. Do not act on this answer."));
  } else {
    const inner = el("div", {},
      el("div", {}, el("b", { text: "Intent " }), d.intent),
      el("div", {}, el("b", { text: "Recommendation " }), d.recommendation, d.confidence === null || d.confidence === undefined ? "" : ` · confidence ${Number(d.confidence).toFixed(2)}`),
      el("div", {}, el("b", { text: "Findings " }), String(d.findings)));
    if (d.tools.length) inner.append(el("div", {}, el("b", { text: "Tools " }), ...d.tools.flatMap((t, i) => [i ? ", " : "", el("code", { text: t })])));
    if (d.evidence.length) inner.append(el("div", {}, el("b", { text: "Evidence" }), el("ul", {}, ...d.evidence.map((x) => el("li", {}, el("code", { text: x }))))));
    body.append(el("details", { class: "details md" }, el("summary", { text: `${d.agent} · ${Number(d.seconds).toFixed(1)} s` }), inner));
  }
  return el("div", { class: "msg bot" }, el("span", { class: "av" }, icon("hub")), body);
}

// Small Markdown subset for agent answers, built as DOM nodes (no HTML is ever parsed): headings, lists, tables,
// paragraphs, **bold**, *italic* and `code`.
function markdown(src) {
  const root = el("div", { class: "md" });
  const lines = String(src || "").replace(/\r\n?/g, "\n").split("\n");
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    let m;
    if ((m = line.match(/^(#{1,6})\s+(.*)$/))) { root.append(el(m[1].length <= 2 ? "h3" : "h4", {}, ...inline(m[2]))); i++; continue; }
    if (/^\s*\|.*\|\s*$/.test(line) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
      const cells = (s) => s.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      const t = el("table", {}, el("thead", {}, el("tr", {}, ...cells(line).map((c) => el("th", {}, ...inline(c))))));
      const tb = el("tbody");
      i += 2;
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) { tb.append(el("tr", {}, ...cells(lines[i]).map((c) => el("td", {}, ...inline(c))))); i++; }
      t.append(tb);
      root.append(el("div", { style: "overflow-x:auto" }, t));
      continue;
    }
    if (/^\s*([-*+]|\d+[.)])\s+/.test(line)) {
      const ordered = /^\s*\d/.test(line);
      const list = el(ordered ? "ol" : "ul");
      while (i < lines.length && /^\s*([-*+]|\d+[.)])\s+/.test(lines[i])) {
        list.append(el("li", {}, ...inline(lines[i].replace(/^\s*([-*+]|\d+[.)])\s+/, ""))));
        i++;
      }
      root.append(list);
      continue;
    }
    const para = [];
    while (i < lines.length && lines[i].trim() && !/^(#{1,6}\s|\s*([-*+]|\d+[.)])\s+|\s*\|)/.test(lines[i])) { para.push(lines[i]); i++; }
    if (!para.length) { para.push(lines[i]); i++; }
    const p = el("p");
    para.forEach((x, k) => { if (k) p.append(el("br")); p.append(...inline(x)); });
    root.append(p);
  }
  return root;
}

function inline(s) {
  const out = [];
  const re = /(`[^`]+`|\*\*[^*]+\*\*|__[^_]+__|\*[^*\s][^*]*\*)/g;
  let last = 0, m;
  while ((m = re.exec(s))) {
    if (m.index > last) out.push(s.slice(last, m.index));
    const t = m[0];
    if (t[0] === "`") out.push(el("code", { text: t.slice(1, -1) }));
    else if (t.startsWith("**") || t.startsWith("__")) out.push(el("strong", { text: t.slice(2, -2) }));
    else out.push(el("em", { text: t.slice(1, -1) }));
    last = m.index + t.length;
  }
  if (last < s.length) out.push(s.slice(last));
  return out;
}

boot();
