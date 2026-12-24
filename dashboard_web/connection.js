/* Reading /api/data. Nothing here draws anything and nothing here invents a figure:
   without a valid answer NET.data stays as it was (marked stale) or null.

   NET.state: "load"    first read under way
              "ok"      data is current
              "busy"    the server is writing or limiting requests (503, 429)
              "locked"  access token missing or wrong (401), data removed
              "down"    no answer, or an answer that cannot be read
              "nocalls" the server answers but does not send calls[] yet */
const RETRY_MS = 10000, REFRESH_MS = 30000, GIVE_UP_MS = 60000, TOKEN_KEY = "tdr_api_token";
const NET = { data: null, state: "load", triedToken: false };

const store = {  // private browsing can refuse storage, the page must still work
  get(key) { try { return localStorage.getItem(key); } catch { return null; } },
  set(key, value) { try { value == null || value === "" ? localStorage.removeItem(key) : localStorage.setItem(key, value); } catch { /* keep going */ } },
};

/* A token may arrive in the address once. Keep it, then take it out so that copied links never carry it. */
(() => {
  const u = new URL(location.href), token = u.searchParams.get("token");
  if (token === null) return;
  if (token) store.set(TOKEN_KEY, token);
  u.searchParams.delete("token");
  history.replaceState(history.state, "", u);
})();

const asDate = v => {  // server times are local port time without a zone. A bare date would be read as UTC
  if (!v) return null;
  const d = new Date(/^\d{4}-\d{2}-\d{2}$/.test(v) ? v + "T00:00:00" : v);
  return isNaN(d) ? null : d;
};
const asNumber = v => typeof v === "number" && Number.isFinite(v) ? v : null;
const asList = v => Array.isArray(v) ? v : [];

function intake(raw) {
  if (!raw || !Array.isArray(raw.calls)) return null;
  const calls = [], held = asList(raw.held).slice(), numbers = ["stay", "gross", "net", "stop", "conts", "teu", "nmph", "gmph", "vmph", "craneCount"];
  for (const c of raw.calls) {
    const x = { ...c, id: String(c.id), name: String(c.name || ""), voyage: String(c.voyage || ""), op: String(c.op || ""), berth: String(c.berth || ""),
      atb: asDate(c.atb), atd: asDate(c.atd), qc: asList(c.qc), delays: asList(c.delays), breaks: Array.isArray(c.breaks) ? c.breaks : null, flags: asList(c.flags), wait: c.wait || null, cargo: c.cargo || null };
    for (const k of numbers) x[k] = asNumber(c[k]);
    // Without ATB a call fits no period. Say so instead of dropping it
    if (x.atb) calls.push(x); else held.push({ ship: `${x.name} · ${x.voyage}`, file: c.source || "", noAtb: true, report: String(c.reportId ?? c.id) });
  }
  calls.sort((a, b) => b.atb - a.atb);
  const ships = new Map(), byName = (a, b) => a[1].localeCompare(b[1], "vi", { numeric: true });
  for (const c of calls) { const key = c.shipKey || c.name; if (!ships.has(key)) ships.set(key, c.name); }
  const listOf = key => [...new Set(calls.map(c => c[key]).filter(Boolean))].sort((a, b) => a.localeCompare(b, "vi", { numeric: true }));
  const last = raw.lastBatch;
  return { calls, held, ships: [...ships].sort(byName), ops: listOf("op"), berths: listOf("berth"),
    version: String(raw.version || raw.meta?.version || ""), provisional: raw.meta?.totalsProvisional === true, csv: raw.meta?.dbStatus === "csv_fallback", kpi: asNumber(raw.kpi) ?? asNumber(raw.meta?.kpiTarget) ?? 45, readAt: asDate(raw.readAt) || new Date(),
    last: last ? { at: asDate(last.at), processed: asNumber(last.processed) || 0, skipped: asNumber(last.skipped) || 0, held: asList(last.held), reports: asList(last.reports).map(String) } : null };
}

const fingerprint = raw => JSON.stringify([raw.calls, raw.held, raw.lastBatch, raw.kpi, raw.version, raw.meta?.kpiTarget, raw.meta?.totalsProvisional, raw.meta?.dbStatus]);
let seen = "", timer = 0, onChange = () => {};

/* Calls onChange("data") for new figures, "state" when only the condition changed, "time" when the figures are the same as before. */
let running = null;
const load = () => running ||= read().finally(() => running = null);  // a click during a background read waits for that same read
async function read() {
  clearTimeout(timer);
  const before = NET.state, token = store.get(TOKEN_KEY), stop = new AbortController(), limit = setTimeout(() => stop.abort(), GIVE_UP_MS);
  let what = "state";
  try {
    const r = await fetch("/api/data", { headers: token ? { "X-API-Token": token } : {}, cache: "no-store", signal: stop.signal });
    if (r.status === 401) { NET.state = "locked"; NET.data = null; seen = ""; NET.triedToken = !!token; store.set(TOKEN_KEY, null); }
    else if (r.status === 503 || r.status === 429) NET.state = "busy";
    else if (!r.ok) NET.state = "down";
    else {
      const raw = await r.json(), data = intake(raw);
      if (!data) NET.state = "nocalls";
      else {
        const now = fingerprint(raw), same = NET.data && now === seen;
        if (same) NET.data.readAt = data.readAt; else NET.data = data;
        seen = now; NET.state = "ok"; what = !same ? "data" : before === "ok" ? "time" : "state";
      }
    }
  } catch { NET.state = "down"; }
  clearTimeout(limit);
  if (NET.state !== "locked") timer = setTimeout(tick, NET.state === "ok" ? REFRESH_MS : RETRY_MS);
  onChange(what === "state" && before === NET.state && before !== "locked" ? "time" : what);
}
const tick = () => document.hidden ? (timer = 0) : load();  // a hidden tab asks nothing, it reads again when shown
document.addEventListener("visibilitychange", () => { if (!document.hidden && !timer && NET.state !== "locked") load(); });
const stale = () => !!NET.data && NET.state !== "ok";
