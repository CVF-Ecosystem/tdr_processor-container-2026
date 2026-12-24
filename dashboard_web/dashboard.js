/* State in the address, Back and Forward, clicks and keys, drawing the page. */
const root = document.getElementById("root"), sayBox = document.getElementById("say");

/* ---------- Address ---------- */
const QC_PAGES = ["cranes", "delays"], GROUPED = ["market", "forecast", "berthplan"], isDay = v => /^\d{4}-\d{2}-\d{2}$/.test(v || "") ? v : "";
function readAddress() {
  const q = new URLSearchParams(location.search), tab = q.get("tab") || "overview", page = tab === "operators" ? "cranes" : tab;
  Object.assign(S, { page: [...PAGES, "more"].includes(page) ? page : "overview", from: isDay(q.get("from")), to: isDay(q.get("to")), op: q.get("op") || "", berth: q.get("berth") || "", vessel: q.get("vessel") || "",
    crane: QC7.includes(q.get("crane")) ? q.get("crane") : "", by: BY.includes(q.get("by")) ? q.get("by") : "", low: q.get("low") === "1", sort: SORTS[(q.get("sort") || "").split(".")[0]] ? q.get("sort") : "", find: q.get("q") || "", pg: Math.max(0, (parseInt(q.get("p"), 10) || 1) - 1), open: q.get("open") || "", todo: ["1", "new"].includes(q.get("todo")) ? q.get("todo") : "",
    per: [...BY, "year"].includes(q.get("per")) ? q.get("per") : "", rank: q.get("rank") === "busy" ? "busy" : "", mon: /^\d{4}-\d{2}$/.test(q.get("mon") || "") ? q.get("mon") : "", kpiPanel: false, kpiText: null, kpiBad: false });
}
function addressOf(change = {}) {
  const s = { ...S, ...change }, u = new URLSearchParams(), list = ["overview", "vessels"].includes(s.page), other = change.page && change.page !== S.page;
  const put = (k, v) => v && u.set(k, v);
  put("tab", s.page === "overview" ? "" : s.page); for (const k of ["from", "to", "op", "berth", "vessel"]) put(k, s[k]);
  if (QC_PAGES.includes(s.page)) put("crane", s.crane); if (s.page === "cranes") put("by", s.by); if (list) put("low", s.low ? "1" : "");
  if (s.page === "vessels") { put("sort", s.sort); put("q", s.find); }
  if (!other && GROUPED.includes(s.page)) { put("per", s.per); if (s.page === "berthplan") { put("rank", s.rank); put("mon", s.mon); } }
  if (!other) { put("p", s.pg ? String(s.pg + 1) : ""); put("open", s.open); put("todo", s.todo); }
  return location.pathname + (u.size ? "?" + u : "");
}
/* An old link names a ship, the data groups spellings of one ship under one key */
function matchShip() { if (S.vessel && NET.data && !NET.data.ships.some(x => x[0] === S.vessel)) { const same = NET.data.calls.find(c => c.name.toLowerCase() === S.vessel.toLowerCase()); if (same) S.vessel = same.shipKey || same.name; } }

/* ---------- Drawing ---------- */
const signOf = el => el.tagName + JSON.stringify({ ...el.dataset }) + (el.id || (Object.keys(el.dataset).length ? "" : el.className.split?.(" ")[0] || ""));
const keyOf = el => { if (!el || !root.contains(el)) return null; const sign = signOf(el); return { sign, i: [...root.querySelectorAll(el.tagName)].filter(x => signOf(x) === sign).indexOf(el) }; };
const byKey = key => { const all = key ? [...root.querySelectorAll(key.sign.split("{")[0])].filter(x => signOf(x) === key.sign) : []; return all[key?.i] || all[0]; };
const panelBody = () => root.querySelector(".drawer .body"), panelKey = () => S.kpiPanel ? "kpi" : S.open ? "open/" + S.open : S.todo ? "todo/" + S.todo : "";
/* While the cursor is in a date box, redraw everything around the box and leave the box itself alone.
   Replacing it would throw the cursor back to the first part of the date. */
function weave(html) {
  let old = document.activeElement; if (old?.type !== "date" || !root.contains(old)) return false;
  const next = document.createElement("div"); next.innerHTML = html;
  let now = next.querySelector(`[data-f="${old.dataset.f}"]`); if (!now) return false;
  old.className = now.className;
  for (; old !== root; old = old.parentElement, now = now.parentElement) {
    while (old.previousSibling) old.previousSibling.remove(); while (old.nextSibling) old.nextSibling.remove();
    const all = [...now.parentElement.childNodes], i = all.indexOf(now); old.before(...all.slice(0, i)); old.after(...all.slice(i + 1));
  }
  return true;
}
let drawnPanel = "", drawnDay = "";  // periods depend on today, so a new day draws the page again
function render({ y = scrollY, focus = keyOf(document.activeElement), inner } = {}) {
  document.documentElement.dataset.theme = S.theme; document.documentElement.lang = S.lang; document.title = `${headName(S.page)} · TDR Tân Thuận`;
  const typing = document.activeElement?.matches?.("input[type=search],input[type=text],input[type=password]") ? document.activeElement : null, caret = typing && [typing.selectionStart, typing.selectionEnd], typed = typing?.type === "password" ? typing.value : null;
  const panel = NET.data ? panelKey() : "", samePanel = panel && panel === drawnPanel, scrolls = [".blank", ".nums", ".boardPanel .cards"].map(k => [k, root.querySelector(k)?.scrollTop || 0]); inner ??= samePanel ? panelBody()?.scrollTop : 0;
  const calls = NET.data ? scoped() : [], items = NET.data ? todo() : [];
  const html = `<div class="app" ${panel ? "inert" : ""}>${sideNav()}<main>${topBar(NET.data ? exportRows(calls) : [])}${pageBody(calls, items)}</main></div><div ${panel ? "inert" : ""}>${bottomNav()}</div>${sidePart(items)}`, kept = weave(html);
  if (!kept) root.innerHTML = html;
  history.replaceState(history.state, "", addressOf());
  for (const [k, top] of scrolls) if (top && root.querySelector(k)) root.querySelector(k).scrollTop = top;
  drawChart(root); drawStack(root); scrollTo(0, y); drawnPanel = panel; drawnDay = NET.data ? iso(NET.data.readAt) : "";
  if (panel && inner) panelBody().scrollTop = inner;
  if (kept) return;
  let to = byKey(focus);
  if (to?.disabled) to = to.parentElement.querySelector("button:not(:disabled)");
  if (panel && !to?.closest(".drawer")) to = root.querySelector(S.kpiPanel ? "#kpiBox" : ".drawer .btn");
  if (NET.state === "locked" && !NET.data && !to) to = root.querySelector(".keyForm input");
  if (!to) return;
  to.focus({ preventScroll: true });
  if (typed != null && to.type === "password") to.value = typed;
  if (caret && to.matches("input") && to.type !== "date") to.setSelectionRange(...caret);
}
const say = text => { sayBox.textContent = ""; setTimeout(() => sayBox.textContent = text, 30); };

/* ---------- Moving about ---------- */
/* Before leaving an entry, note where the reader was. Back returns to the same place, scroll and focus included. */
const mark = () => history.replaceState({ ...history.state, y: scrollY, inner: panelBody()?.scrollTop || 0, focus: keyOf(document.activeElement) }, "");
function step(change, view = {}) { mark(); Object.assign(S, change); if (view.layer) openedAt = Date.now(); history.pushState({ depth: (history.state?.depth || 0) + (view.layer ? 1 : 0), layer: !!view.layer }, "", addressOf()); render(view); }
const goTo = page => step({ page, low: page === "vessels" || page === "overview" ? S.low : false, find: "", pg: 0, open: "", todo: "", per: "", rank: "", mon: "", kpiText: null, kpiBad: false }, { y: 0 });
let openedAt = 0;  // when the side panel came up
function closePanel() {
  if (history.state?.layer) return history.back();
  S.open = S.todo = ""; S.kpiPanel = false; render({ focus: null });  // opened from a saved link: nothing to go back to
}
addEventListener("popstate", () => { document.activeElement?.blur(); const at = history.state || {}; readAddress(); matchShip(); render({ y: at.y || 0, focus: at.focus || null, inner: at.inner || 0 }); });
if ("scrollRestoration" in history) history.scrollRestoration = "manual";

function saveFile([name, table]) {
  const url = URL.createObjectURL(new Blob([csvText(table)], { type: "text/csv" }));
  Object.assign(document.createElement("a"), { href: url, download: name }).click(); setTimeout(() => URL.revokeObjectURL(url), 60000);
}
function setKpi(text) {
  const v = kpiFrom(text); if (v == null) { S.kpiBad = true; return render(); }
  store.set(KPI_KEY, v === NET.data.kpi ? null : v); S.kpiText = null; S.kpiBad = false; if (S.kpiPanel) closePanel(); else render(); say(L(`Đã đổi mức KPI thành ${kpiShown()}`, `KPI is now ${kpiShown()}`));
}
async function reread(button) {
  const label = button.textContent; button.disabled = true; button.textContent = L("Đang đọc", "Reading");
  await load();
  if (button.isConnected) { button.disabled = false; button.textContent = label; }  // nothing changed, so the page was not redrawn
  const now = root.querySelector('[data-act="refresh"]'); if (!now) return;
  if (NET.state !== "ok") return say(L("Chưa đọc được số liệu mới", "New figures could not be read"));
  now.textContent = L("Đã đọc lại", "Up to date"); say(stampText());
  setTimeout(() => { if (now.isConnected) now.textContent = L("Làm mới", "Refresh"); }, 2000);
}
const ACTIONS = {
  refresh: reread, retry: reread, close: closePanel,
  theme() { S.theme = S.theme === "dark" ? "light" : "dark"; store.set("tdr_web_theme", S.theme);  /* not tdr_theme: the old Dashboard writes "dark" there on every visit */ render(); },
  low() { step({ low: !S.low, pg: 0 }); },
  clear() { step({ from: "", to: "", op: "", berth: "", vessel: "", low: false, find: "", pg: 0 }); },
  scope() { S.scope = !S.scope; render(); },
  todo() { step({ todo: "1" }, { layer: true }); }, recent() { step({ todo: "new" }, { layer: true }); },
  kpi() { step({ kpiPanel: true, kpiText: kpiShown(), kpiBad: false }, { layer: true }); root.querySelector("#kpiBox").select(); },
  kpibase() { setKpi(String(NET.data.kpi)); },
  export() { saveFile(exportFile()); },
};

root.addEventListener("click", e => {
  const t = e.target.closest("[data-go],[data-act],[data-open],[data-pg],[data-crane],[data-by],[data-sort],[data-lang],[data-line],[data-per],[data-rank],[data-mon]"); if (!t || t.disabled) return;
  if (Date.now() - openedAt < 500 && (e.detail > 1 || t.matches(".veil"))) return;  // second half of a double click must not close what the first half opened
  const d = t.dataset; settleDate();  // a date typed just before this click counts
  if (d.go) { if (e.ctrlKey || e.metaKey || e.shiftKey) return; e.preventDefault(); if (d.go !== S.page || S.open) goTo(d.go); return; }
  if (t.matches("tr[tabindex]")) t.focus({ preventScroll: true });
  if (d.open) return step({ open: d.open }, { layer: true });
  if (d.sort) { const now = sortNow(); return step({ sort: `${d.sort}.${now.key === d.sort && !now.down ? "desc" : "asc"}`, pg: 0 }); }  // first click: lowest first
  if ("crane" in d) { const picker = t.closest(".cranes"); step({ crane: d.crane, pg: 0 }, picker ? {} : { y: 0, focus: { sign: `BUTTON${JSON.stringify({ crane: d.crane })}`, i: 0 } }); return; }
  if (d.by) { S.by = d.by; return render(); }
  if (d.line) return step({ op: S.op === d.line ? "" : d.line, pg: 0 });
  for (const k of ["per", "rank", "mon"]) if (d[k]) {
    const i = [...t.parentElement.children].indexOf(t); S[k] = d[k]; if (k !== "mon") S.pg = 0; else root.querySelector(".boardPanel .cards").scrollTop = 0; render();
    if (k === "mon") { const pair = [...root.querySelectorAll(".boardPanel [data-mon]")]; (pair[i].disabled ? pair[1 - i] : pair[i]).focus({ preventScroll: true }); }  // the month in the button changed, keep the place
    return;
  }
  if (d.pg) { S.pg += +d.pg; render();
    if (innerWidth <= 1069) { const list = root.querySelector("main [data-pg]").closest(".panel"); if (list.getBoundingClientRect().top < 0) list.scrollIntoView(); }  // cards are tall: start the new page at its first card
    return;
  }
  if (d.lang) { S.lang = d.lang; store.set("tdr_lang", d.lang); return render(); }
  ACTIONS[d.act]?.(t);
});
root.addEventListener("change", e => {
  const box = e.target, d = box.dataset, value = box.value;
  if (box.type === "date") { dateBox = box; clearTimeout(dateWait); if (Date.now() - dateKey < 1500) dateWait = setTimeout(settleDate, 1500, true); else settleDate(); return; }
  settleDate();
  if ("span" in d) { if (value !== "custom") step({ span: value, from: spans().find(x => x[0] === value)?.[2] || "", to: "", pg: 0 }); }
  else if ("order" in d) step({ sort: value, pg: 0 });
  else if (d.f) step({ [d.f]: value, pg: 0 });
});
/* A typed date reports a change at every digit. Redrawing then would break the typing, so wait for a pause, Enter, or the next click.
   A year still being typed (0002, 0020) is not a date yet. */
let dateKey = 0, dateWait = 0, dateBox = null;
function settleDate(onTimer) {
  const box = dateBox; clearTimeout(dateWait); if (!box) return;
  if (onTimer === true && document.activeElement?.matches("select")) { dateWait = setTimeout(settleDate, 500, true); return; }  // never close a list the reader is opening
  dateBox = null; const v = box.value, k = box.dataset.f;
  if (box.isConnected && v !== S[k] && !(v && +v.slice(0, 4) < 2000)) step({ [k]: v, pg: 0 });
}
root.addEventListener("input", e => {
  if (e.target.matches("[type=search]") && !e.isComposing) search(e.target);
  if (e.target.id === "kpiBox") S.kpiText = e.target.value;
});
const search = box => { S.find = box.value; S.pg = 0; render(); };  // not while an input method is still joining a letter and its accent
root.addEventListener("compositionend", e => { if (e.target.matches("[type=search]")) search(e.target); });
root.addEventListener("submit", e => {
  e.preventDefault(); const input = e.target.querySelector("input");
  if (e.target.dataset.form === "kpi") return setKpi(input.value);
  if (!input.value.trim()) return input.focus();
  store.set(TOKEN_KEY, input.value.trim()); input.value = ""; load();
});
root.addEventListener("keydown", e => {
  if (e.target.type === "date") { dateKey = Date.now(); if (e.key === "Enter") settleDate(); }
  if (e.key === "Enter" && e.target.matches("tr[tabindex]")) { e.preventDefault(); e.target.click(); }  // else the same Enter would press the button that takes the focus
});
root.addEventListener("toggle", e => { if (e.target.dataset?.see) S.see[e.target.dataset.see] = e.target.open; }, true);
addEventListener("keydown", e => { if (e.key === "Escape" && panelKey()) closePanel(); });
const widthStep = () => [768, 1069, 1359, 1479].map(x => innerWidth > x).join(); let lastStep = widthStep(), lastWide = innerWidth, fitting = 0;  // names on the month board depend on its width
addEventListener("resize", () => { const now = widthStep(), same = innerWidth === lastWide; lastWide = innerWidth; if (same) return;  /* a phone hiding its address bar only changes the height */ if (now !== lastStep) { lastStep = now; render(); } else if (S.page === "berthplan" && NET.data) { clearTimeout(fitting); fitting = setTimeout(render, 120); } else { drawChart(root); drawStack(root); } });

/* ---------- New figures ---------- */
/* Never redraw under an open list or a half-typed date. Wait until the reader has let go of the field. */
let touched = 0; for (const type of ["pointerdown", "keydown"]) root.addEventListener(type, e => { if (e.target.matches("select")) touched = Date.now(); });
const inUse = () => { const el = document.activeElement; if (!el || !el.matches("select") || !root.contains(el)) return false; let open = false; try { open = el.matches(":open"); } catch { /* older browser */ } return open || Date.now() - touched < 8000; };
let waiting = 0;
let first = true;  // after F5, or Back from another site, return to the place noted when leaving
function redraw() {
  clearTimeout(waiting); if (NET.data && inUse()) { waiting = setTimeout(redraw, 1000); return; }
  matchShip(); const at = history.state; if (first && NET.data) { first = false; if (at?.y != null) return render({ y: at.y, focus: at.focus, inner: at.inner }); }
  render();
}
let rest = 0;  // browsers may ignore a note written while the page is closing, so write it each time scrolling stops
addEventListener("scroll", () => { clearTimeout(rest); rest = setTimeout(() => { if (NET.data) mark(); }, 150); });
onChange = what => { if (what === "time" && NET.data && iso(NET.data.readAt) === drawnDay) { const stamp = document.getElementById("stamp"); if (stamp) stamp.textContent = stampText(); } else redraw(); };

readAddress(); render(); load();
